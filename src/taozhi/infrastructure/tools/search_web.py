"""全网网页实时搜索工具（MCP / 外部网关 / Bing / DuckDuckGo 多级降级）。"""

from __future__ import annotations

import base64
import html
import inspect
import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from taozhi.config import resolve_setting
from taozhi.infrastructure.mcp.remote_search import search_web_via_mcp
from taozhi.infrastructure.observability.tracing import record_diagnostic

from .channels import ChannelResult, ChannelSpec, degrade
from .outcome import (
    ToolCancelled,
    ToolInvocationError,
    dedupe_items,
    is_http_url,
    raise_if_cancelled,
    result_items,
)

_DDG_RESULT_BLOCK = re.compile(r'<div[^>]+class="[^"]*\bresult\b[^"]*"[^>]*>', re.IGNORECASE)
_DDG_ANCHOR = re.compile(r"<a\b[^>]*>", re.IGNORECASE)

_ANTI_BOT_STATUS = frozenset({202, 403, 429})
_BING_BLOCK_PATTERN = re.compile(r'<li class="b_algo".*?</li>', re.DOTALL)
_BING_LINK_PATTERN = re.compile(
    r'<h2[^>]*>\s*<a[^>]*href="(?P<url>[^"]+)"[^>]*>(?P<title>.*?)</a>', re.DOTALL
)
_BING_SNIPPET_PATTERN = re.compile(r"<p[^>]*>(?P<snippet>.*?)</p>", re.DOTALL)


class _SerpBlockedError(RuntimeError):
    """搜索引擎返回反爬或限流状态码时抛出的内部信号。"""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__(f"HTTP {status_code}")


class _FragmentTextParser(HTMLParser):
    """提取 HTML 片段纯文本并跳过脚本与样式节点。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """记录进入忽略标签状态以过滤脚本和样式节点。"""
        del attrs
        if tag.lower() in {"script", "style"}:
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        """退出对应忽略标签层级。"""
        if tag.lower() in {"script", "style"} and self._skip > 0:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        """收集非跳过区域内的纯文本数据。"""
        if self._skip == 0 and data:
            self._parts.append(data)

    def text(self) -> str:
        """返回空白折叠后的纯文本。"""
        return re.sub(r"\s+", " ", " ".join(self._parts)).strip()


def _clean_html(fragment: str) -> str:
    """用标准库解析器去掉标签并反转义，得到单行文本。"""
    parser = _FragmentTextParser()
    parser.feed(fragment or "")
    parser.close()
    return parser.text()


def _anchor(block: str, css_class: str) -> tuple[str, str]:
    """返回结果块内指定 class 的第一个锚点的链接与内文。"""
    for match in _DDG_ANCHOR.finditer(block):
        tag = match.group(0)
        if re.search(rf'class="[^"]*\b{re.escape(css_class)}\b[^"]*"', tag, re.IGNORECASE):
            href = re.search(r'href="([^"]*)"', tag, re.IGNORECASE)
            close = block.find("</a>", match.end())
            inner = block[match.end() : close] if close != -1 else ""
            return (href.group(1) if href else ""), inner
    return "", ""


def _ddg_target(href: str) -> str:
    """还原 DuckDuckGo 跳转壳中的真实目标地址。"""
    url = html.unescape(href or "").strip()
    if url.startswith("//"):
        url = "https:" + url
    elif url.startswith("/"):
        url = "https://duckduckgo.com" + url
    match = re.search(r"[?&]uddg=([^&]+)", url)
    if match:
        url = unquote(match.group(1))
    return html.unescape(url).strip()


def _is_ad_block(opening: str, url: str) -> bool:
    """广告结果不进入证据池。"""
    lowered = url.lower()
    return (
        "result--ad" in opening.lower()
        or "duckduckgo.com/y.js" in lowered
        or "ad_domain=" in lowered
    )


def _normalize_items(
    items: list[dict[str, Any]],
    limit: int,
    *,
    default_source: str = "web",
) -> list[dict[str, Any]]:
    """只保留带标题与公网链接的条目，统一字段并去重后截断。"""
    cleaned = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        url = str(item.get("url") or "").strip()
        if not title or not is_http_url(url):
            continue
        lowered = url.lower()
        if "duckduckgo.com/y.js" in lowered or "ad_domain=" in lowered:
            continue
        snippet = str(item.get("snippet") or "").strip()
        cleaned.append(
            {
                "title": title,
                "url": url,
                "snippet": snippet or None,
                "source": str(item.get("source") or "").strip() or default_source,
            }
        )
    return dedupe_items(cleaned)[:limit]


def search_duckduckgo_html(
    query: str,
    *,
    limit: int = 10,
    timeout: float = 12.0,
    source: str = "duckduckgo",
    raise_on_block: bool = False,
) -> list[dict[str, Any]]:
    """通过 DuckDuckGo HTML 端点执行免密钥全网检索并解析跳转链接。"""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    results: list[dict[str, Any]] = []
    with httpx.Client(headers=headers, timeout=timeout, follow_redirects=True) as client:
        resp = client.post("https://html.duckduckgo.com/html/", data={"q": query})
        if resp.status_code in _ANTI_BOT_STATUS:
            record_diagnostic("tool.search_blocked", "fallback", None)
            if raise_on_block:
                raise _SerpBlockedError(resp.status_code)
            return []
        resp.raise_for_status()
        openings = list(_DDG_RESULT_BLOCK.finditer(resp.text))
        for index, opening in enumerate(openings):
            end = openings[index + 1].start() if index + 1 < len(openings) else len(resp.text)
            block = resp.text[opening.end() : end]
            href, title_html = _anchor(block, "result__a")
            actual_url = _ddg_target(href)
            clean_title = _clean_html(title_html)
            if not clean_title or not actual_url or _is_ad_block(opening.group(0), actual_url):
                continue
            _, snippet_html = _anchor(block, "result__snippet")
            results.append(
                {
                    "title": clean_title,
                    "snippet": _clean_html(snippet_html),
                    "url": actual_url,
                    "source": source,
                }
            )
            if len(results) >= limit:
                break
    return results


def _resolve_bing_url(url: str) -> str:
    """还原 Bing 跳转壳链接中的真实目标地址。"""
    raw = html.unescape(url)
    parsed = urlparse(raw)
    if "/ck/a" not in parsed.path:
        return raw
    encoded = (parse_qs(parsed.query).get("u") or [""])[0]
    if not encoded:
        return raw
    if encoded.startswith("a1"):
        encoded = encoded[2:]
    try:
        decoded = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode(
            "utf-8", "ignore"
        )
    except Exception:
        return raw
    return decoded if decoded.startswith("http") else raw


def search_bing_html(
    query: str,
    *,
    limit: int = 10,
    timeout: float = 12.0,
    source: str = "bing",
    raise_on_block: bool = False,
) -> list[dict[str, Any]]:
    """通过 Bing HTML 端点执行备用全网检索。"""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    results: list[dict[str, Any]] = []
    with httpx.Client(headers=headers, timeout=timeout, follow_redirects=True) as client:
        resp = client.get(
            "https://www.bing.com/search", params={"q": query, "count": max(limit, 10)}
        )
        if resp.status_code in _ANTI_BOT_STATUS:
            record_diagnostic("tool.search_blocked", "fallback", None)
            if raise_on_block:
                raise _SerpBlockedError(resp.status_code)
            return []
        resp.raise_for_status()
        for block in _BING_BLOCK_PATTERN.findall(resp.text):
            link = _BING_LINK_PATTERN.search(block)
            if not link:
                continue
            snippet_match = _BING_SNIPPET_PATTERN.search(block)
            title = html.unescape(re.sub(r"<[^<]+?>", "", link.group("title")).strip())
            snippet = (
                html.unescape(re.sub(r"<[^<]+?>", "", snippet_match.group("snippet")).strip())
                if snippet_match
                else ""
            )
            if not title:
                continue
            results.append(
                {
                    "title": title,
                    "snippet": snippet,
                    "url": _resolve_bing_url(link.group("url")),
                    "source": source,
                }
            )
            if len(results) >= limit:
                break
    return results


def _mcp_channel(query: str, limit: int, timeout: float) -> ChannelResult:
    """远端 Exa MCP 网页搜索通道。"""
    if not str(resolve_setting("mcp_search_url", "ECOM_MCP_SEARCH_URL") or "").strip():
        try:
            items = _normalize_items(search_web_via_mcp(query, limit=limit, timeout=timeout), limit)
            return ChannelResult("exa-mcp", "ok" if items else "empty", items=items)
        except Exception as exc:
            return ChannelResult("exa-mcp", "unavailable", error=str(exc)[:200])
    try:
        items = _normalize_items(search_web_via_mcp(query, limit=limit, timeout=timeout), limit)
    except ToolCancelled:
        raise
    except (TimeoutError, httpx.TimeoutException) as exc:
        return ChannelResult("exa-mcp", "timeout", error=str(exc)[:200])
    except Exception as exc:
        return ChannelResult("exa-mcp", "unavailable", error=str(exc)[:200])
    return ChannelResult("exa-mcp", "ok" if items else "empty", items=items)


def _gateway_channel(custom_url: str, query: str, limit: int, timeout: float) -> ChannelResult:
    """外部配置网页搜索网关通道（复用 search_web.httpx 便于单测替身）。"""
    try:
        with httpx.Client(timeout=timeout) as client:
            headers = {"Content-Type": "application/json"}
            key = str(resolve_setting("web_search_key", "ECOM_WEB_SEARCH_KEY") or "").strip()
            if key:
                headers["X-API-Key"] = key
            resp = client.post(custom_url, json={"query": query, "limit": limit}, headers=headers)
            resp.raise_for_status()
            raw = result_items(
                resp.json(),
                "results",
                limit,
                required=("title", "url"),
                url_required=True,
            )
            items = _normalize_items(raw, limit, default_source="gateway")
    except ToolCancelled:
        raise
    except (TimeoutError, httpx.TimeoutException) as exc:
        return ChannelResult("web-gateway", "timeout", error=str(exc)[:200])
    except ToolInvocationError as exc:
        return ChannelResult("web-gateway", "invalid", error=exc.code, error_code=exc.code)
    except Exception as exc:
        return ChannelResult("web-gateway", "unavailable", error=str(exc)[:200])
    return ChannelResult("web-gateway", "ok" if items else "empty", items=items)


def _invoke_serp(engine: Any, query: str, limit: int, timeout: float) -> list[dict[str, Any]]:
    """调用直连搜索引擎函数并在支持时开启反爬阻塞异常透传。"""
    try:
        params = inspect.signature(engine).parameters
    except (TypeError, ValueError):
        params = {}
    if "raise_on_block" in params:
        return engine(query, limit=limit, timeout=timeout, raise_on_block=True)
    return engine(query, limit=limit, timeout=timeout)


def _serp_channel(name: str, engine: Any, query: str, limit: int, timeout: float) -> ChannelResult:
    """执行直连 HTML 搜索引擎通道并归一化通道状态。"""
    try:
        items = _normalize_items(_invoke_serp(engine, query, limit, timeout), limit)
    except ToolCancelled:
        raise
    except _SerpBlockedError as exc:
        status = "rate_limited" if exc.status_code == 429 else "blocked"
        return ChannelResult(name, status, error=str(exc))
    except (TimeoutError, httpx.TimeoutException) as exc:
        return ChannelResult(name, "timeout", error=str(exc)[:200])
    except Exception as exc:
        return ChannelResult(name, "unavailable", error=str(exc)[:200])
    return ChannelResult(name, "ok" if items else "empty", items=items)


def search_web(
    query: str,
    limit: int = 10,
    timeout: float = 12.0,
) -> list[dict[str, Any]]:
    """检索公开网页，依次尝试远端 MCP、外部网关、Bing、DuckDuckGo。"""
    raise_if_cancelled()
    clean_query = query.strip()
    if not clean_query:
        return []
    safe_limit = max(1, min(int(limit), 20))
    total_budget = max(1.0, float(timeout))
    specs: list[ChannelSpec] = [
        ChannelSpec(
            "exa-mcp",
            lambda remaining: _mcp_channel(clean_query, safe_limit, remaining),
            timeout=max(1.0, total_budget * 0.4),
            retries=0,
        ),
    ]
    custom_url = str(resolve_setting("web_search_url", "ECOM_WEB_SEARCH_URL") or "").strip()
    if custom_url:
        specs.append(
            ChannelSpec(
                "web-gateway",
                lambda remaining: _gateway_channel(custom_url, clean_query, safe_limit, remaining),
                timeout=total_budget,
            )
        )
    specs.extend(
        [
            ChannelSpec(
                "bing",
                lambda remaining: _serp_channel(
                    "bing", search_bing_html, clean_query, safe_limit, remaining
                ),
                timeout=min(8.0, total_budget),
            ),
            ChannelSpec(
                "duckduckgo",
                lambda remaining: _serp_channel(
                    "duckduckgo", search_duckduckgo_html, clean_query, safe_limit, remaining
                ),
                timeout=min(8.0, total_budget),
            ),
        ]
    )
    result = degrade("search_web", specs, limit=safe_limit, budget_seconds=total_budget)
    if result.status == "error":
        raise ToolInvocationError(result.error_code or "tool.channel_unavailable")
    return result.items
