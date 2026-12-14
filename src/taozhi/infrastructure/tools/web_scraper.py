"""网页深度抓取与正文清洗提取器（内置逐跳 SSRF 校验、隐藏节点过滤与流式读取）。"""

from __future__ import annotations

import re
import time
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from taozhi.config import proxy_configured
from taozhi.domain.errors import Denied
from taozhi.domain.url_guard import resolve_all_public_ips, resolve_public_http_target
from taozhi.infrastructure.mcp.remote_search import fetch_page_via_mcp
from taozhi.infrastructure.observability.tracing import record_diagnostic
from taozhi.infrastructure.tools.egress import PinnedTransport
from taozhi.infrastructure.tools.outcome import ToolCancelled, raise_if_cancelled

_MAX_REDIRECTS = 3
_MAX_BYTES = 2 * 1024 * 1024
_TEXT_CONTENT_TYPES = frozenset(
    {
        "text/html",
        "text/plain",
        "application/xhtml+xml",
        "application/json",
        "application/xml",
        "text/xml",
    }
)
_HIDDEN_STYLE_RE = re.compile(
    r"(?:display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:[;\s]|$)|font-size\s*:\s*0(?:px|em|rem|%)?)",
    re.IGNORECASE,
)


def _error(
    url: str,
    message: str,
    code: str = "",
    status_code: int | None = None,
) -> dict[str, Any]:
    """构造统一的抓取错误回执；错误原因不占用正文文本。"""
    return {
        "url": url,
        "status": "error",
        "title": "",
        "text": "",
        "truncated": False,
        "status_code": status_code,
        "error": message,
        "error_code": code or None,
    }


def _mcp_page_result(
    url: str,
    text: str,
    char_limit: int,
    status_code: int | None,
) -> dict[str, Any]:
    """把远端 MCP 抓取文本归一为工具回执，并执行 2 MiB 上限校验。"""
    if len(text.encode("utf-8")) > _MAX_BYTES:
        record_diagnostic("tool.response_too_large", "failed")
        return _error(url, "响应体超过大小上限", "RESPONSE_TOO_LARGE", status_code=status_code)
    return {
        "url": url,
        "status": "ok",
        "title": "",
        "text": text[:char_limit],
        "truncated": len(text) > char_limit,
        "status_code": status_code,
        "error": None,
        "error_code": None,
    }


_PERMANENT_NOT_FOUND = frozenset({404, 410, 451})


class _PageTextParser(HTMLParser):
    """标准库 HTML 正文提取器：过滤脚本、隐藏防注入节点与版头尾噪音。"""

    _SKIP_TAGS = frozenset(
        {"script", "style", "svg", "noscript", "template", "nav", "footer", "header", "aside"}
    )
    _VOID_TAGS = frozenset(
        {
            "area",
            "base",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "param",
            "source",
            "track",
            "wbr",
        }
    )
    _MAIN_TAGS = frozenset({"main", "article"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_stack: list[str] = []
        self._title_depth = 0
        self._main_depth = 0
        self._title_parts: list[str] = []
        self._body_parts: list[str] = []
        self._main_parts: list[str] = []

    @staticmethod
    def _is_hidden_attrs(attrs: list[tuple[str, str | None]]) -> bool:
        """判定元素是否通过 CSS 或 ARIA 属性被视觉隐藏（常见网页提示词注入载体）。"""
        for key, value in attrs:
            low_key = key.lower()
            val = (value or "").strip().lower()
            if low_key == "hidden":
                return True
            if low_key == "aria-hidden" and val == "true":
                return True
            if low_key == "style" and _HIDDEN_STYLE_RE.search(val):
                return True
        return False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """追踪跳过节点栈以及标题和正文容器深度；自闭合 void 标签不入栈。"""
        low = tag.lower()
        if low in self._VOID_TAGS:
            return
        if self._skip_stack or low in self._SKIP_TAGS or self._is_hidden_attrs(attrs):
            self._skip_stack.append(low)
            return
        if low == "title":
            self._title_depth += 1
        elif low in self._MAIN_TAGS:
            self._main_depth += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """忽略自闭合 XHTML 标签，防止 void 元素遮蔽后续正文。"""
        return None

    def handle_endtag(self, tag: str) -> None:
        """在闭合标签处弹出跳过栈或递减容器深度。"""
        low = tag.lower()
        if self._skip_stack:
            if low in self._skip_stack:
                while self._skip_stack:
                    popped = self._skip_stack.pop()
                    if popped == low:
                        break
            return
        if low == "title" and self._title_depth > 0:
            self._title_depth -= 1
        elif low in self._MAIN_TAGS and self._main_depth > 0:
            self._main_depth -= 1

    def handle_data(self, data: str) -> None:
        """按当前所在语义区域累计标题与正文文本。"""
        if not data or self._skip_stack:
            return
        if self._title_depth > 0:
            self._title_parts.append(data)
            return
        self._body_parts.append(data)
        if self._main_depth > 0:
            self._main_parts.append(data)

    def extract(self, char_limit: int) -> tuple[str, str, bool]:
        """返回 (标题, 正文, 是否被截断)。"""
        title = re.sub(r"\s+", " ", " ".join(self._title_parts)).strip()[:150]
        main_text = re.sub(r"\s+", " ", " ".join(self._main_parts)).strip()
        body_text = re.sub(r"\s+", " ", " ".join(self._body_parts)).strip()
        chosen = main_text if len(main_text) >= 200 else body_text
        return title, chosen[:char_limit], len(chosen) > char_limit


def _parse_html_page(content: str, char_limit: int) -> tuple[str, str, bool]:
    """解析 HTML 文档并返回清洗后的标题与正文。"""
    parser = _PageTextParser()
    parser.feed(content)
    parser.close()
    return parser.extract(char_limit)


def _content_type_allowed(value: str) -> bool:
    """仅放行文本类响应，缺失 Content-Type 时按文本处理。"""
    media_type = value.split(";", 1)[0].strip().lower()
    return not media_type or media_type in _TEXT_CONTENT_TYPES


def _read_bounded_stream(response: Any, deadline: float) -> bytes | None:
    """在字节上限与截止时间约束内流式读取响应体；超限时返回 None。"""
    raw_length = response.headers.get("content-length", "")
    if raw_length.isdigit() and int(raw_length) > _MAX_BYTES:
        return None
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_bytes():
        raise_if_cancelled()
        if time.monotonic() >= deadline:
            raise TimeoutError("读取响应体超时")
        total += len(chunk)
        if total > _MAX_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _fetch_with_proxy(
    url: str, headers: dict[str, str], char_limit: int, deadline: float
) -> dict[str, Any] | None:
    """直连受限时通过受控 HTTP 代理抓取公开网页；全解析记录均须公网且流式限流。"""
    if not proxy_configured():
        return None
    current_url = url
    try:
        for _ in range(_MAX_REDIRECTS + 1):
            raise_if_cancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            current_url, _ = resolve_all_public_ips(current_url)
            with httpx.Client(
                headers=headers,
                timeout=max(0.5, remaining),
                follow_redirects=False,
                trust_env=True,
            ) as client:
                with client.stream("GET", current_url) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location", "")
                        if not location:
                            return None
                        current_url = urljoin(current_url, location)
                        continue
                    if response.status_code != 200 or not _content_type_allowed(
                        response.headers.get("content-type", "")
                    ):
                        return None
                    raw_body = _read_bounded_stream(response, deadline)
                    if raw_body is None:
                        return None
                    content = raw_body.decode(response.encoding or "utf-8", errors="replace")
                    title, body, truncated = _parse_html_page(content, char_limit)
                    return {
                        "url": current_url,
                        "status": "ok",
                        "title": title,
                        "text": body,
                        "truncated": truncated,
                        "status_code": response.status_code,
                        "error": None,
                        "error_code": None,
                    }
    except ToolCancelled:
        raise
    except Exception as exc:
        record_diagnostic("tool.proxy", "failed", exc)
    return None


def fetch_web_page(url: str, max_chars: int = 4000, timeout: float = 10.0) -> dict[str, Any]:
    """抓取公网目标网页并清洗提取核心正文文本（禁止 SSRF 访问私网）。"""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.1",
    }
    char_limit = max(200, min(int(max_chars), 20000))
    deadline = time.monotonic() + max(0.5, float(timeout))
    current_url = str(url or "").strip()
    fallback_status: int | None = None
    try:
        for _ in range(_MAX_REDIRECTS + 1):
            raise_if_cancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                record_diagnostic("tool.timeout", "failed")
                return _error(current_url, "抓取超时", "TIMEOUT")
            current_url, target_ip = resolve_public_http_target(current_url)
            host = urlsplit(current_url).hostname or ""
            transport = PinnedTransport(host, target_ip)
            redirect_to: str | None = None
            try:
                with httpx.Client(
                    transport=transport,
                    headers=headers,
                    timeout=max(0.5, remaining),
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    with client.stream("GET", current_url) as response:
                        if response.status_code in (301, 302, 303, 307, 308):
                            location = response.headers.get("location", "")
                            if not location:
                                record_diagnostic("tool.redirect", "failed")
                                return _error(
                                    current_url,
                                    "重定向缺少目标地址",
                                    status_code=response.status_code,
                                )
                            redirect_to = urljoin(current_url, location)
                        elif response.status_code != 200:
                            record_diagnostic(
                                "tool.http", "failed", http_status=response.status_code
                            )
                            if response.status_code in _PERMANENT_NOT_FOUND:
                                return _error(
                                    current_url,
                                    f"目标网页不存在或已下线（HTTP {response.status_code}）",
                                    "NOT_FOUND",
                                    status_code=response.status_code,
                                )
                            fallback_status = response.status_code
                        elif not _content_type_allowed(response.headers.get("content-type", "")):
                            record_diagnostic("tool.content_type", "failed")
                            return _error(
                                current_url,
                                "目标返回非文本内容",
                                "CONTENT_TYPE",
                                status_code=response.status_code,
                            )
                        else:
                            raw_body = _read_bounded_stream(response, deadline)
                            if raw_body is None:
                                record_diagnostic("tool.response_too_large", "failed")
                                return _error(
                                    current_url,
                                    "响应体超过大小上限",
                                    "RESPONSE_TOO_LARGE",
                                    status_code=response.status_code,
                                )
                            encoding = response.encoding or "utf-8"
                            content = raw_body.decode(encoding, errors="replace")
                            title, text, truncated = _parse_html_page(content, char_limit)
                            return {
                                "url": current_url,
                                "status": "ok",
                                "title": title,
                                "text": text,
                                "truncated": truncated,
                                "status_code": response.status_code,
                                "error": None,
                                "error_code": None,
                            }
            finally:
                transport.close()
            if redirect_to is not None:
                current_url = redirect_to
                continue
            if fallback_status is not None:
                proxy_result = _fetch_with_proxy(current_url, headers, char_limit, deadline)
                if proxy_result:
                    return proxy_result
                rem_mcp = max(1.0, deadline - time.monotonic())
                fallback_text = fetch_page_via_mcp(current_url, timeout=rem_mcp)
                if fallback_text:
                    return _mcp_page_result(
                        current_url,
                        fallback_text,
                        char_limit,
                        fallback_status,
                    )
                return _error(
                    current_url,
                    f"HTTP {fallback_status}",
                    status_code=fallback_status,
                )

        record_diagnostic("tool.redirect", "failed")
        return _error(current_url, "重定向次数超过安全上限")
    except ToolCancelled:
        raise
    except Denied as exc:
        record_diagnostic("permission.denied" if exc.status == 403 else "tool.error", "failed", exc)
        return _error(url, exc.message, exc.code)
    except Exception as exc:
        record_diagnostic(
            "tool.timeout"
            if isinstance(exc, (TimeoutError, httpx.TimeoutException))
            else "tool.error",
            "failed",
            exc,
        )
        proxy_result = _fetch_with_proxy(url, headers, char_limit, deadline)
        if proxy_result:
            return proxy_result
        rem_mcp = max(1.0, deadline - time.monotonic())
        fallback_text = fetch_page_via_mcp(url, timeout=rem_mcp)
        if fallback_text:
            return _mcp_page_result(url, fallback_text, char_limit, None)
        return _error(url, f"抓取异常: {type(exc).__name__}")
