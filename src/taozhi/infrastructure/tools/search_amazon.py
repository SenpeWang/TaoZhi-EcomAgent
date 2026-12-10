"""Amazon 全球站跨境商品搜索与结构化提取工具（零虚假兜底）。

通道降级顺序：外部网关 → Amazon 搜索页 → DuckDuckGo → Bing。
统一由通道执行器处理预算、重试、熔断与结果融合；所有通道均无真实结果时返回空列表，
不编造 ASIN 或价格。
"""
from __future__ import annotations

import html
import os
import re
from typing import Any, Callable, Dict, List
from urllib.parse import quote_plus, urlsplit

import httpx

from .channels import ChannelResult, ChannelSpec, degrade
from .search_web import search_bing_html, search_duckduckgo_html
from .outcome import ToolCancelled, ToolInvocationError, dedupe_items, raise_if_cancelled, result_items

AMAZON_BASE_URL = "https://www.amazon.com/"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Referer": "https://www.amazon.com/",
}


def _parse_cards(raw_html: str, limit: int) -> List[Dict[str, Any]]:
    """解析 Amazon 搜索页商品卡片，保持属性顺序无关。

    Args:
        raw_html: 搜索页 HTML。
        limit: 返回条数上限。

    Returns:
        结构化商品条目；无法解析的卡片被跳过。
    """
    openings = list(re.finditer(r'<div[^>]*data-component-type="s-search-result"[^>]*>', raw_html))
    items: List[Dict[str, Any]] = []
    for index, opening in enumerate(openings):
        asin_match = re.search(r'data-asin="([A-Z0-9]{10})"', opening.group(0))
        if asin_match is None:
            continue
        asin = asin_match.group(1)
        end = openings[index + 1].start() if index + 1 < len(openings) else len(raw_html)
        card_html = raw_html[opening.end():end]
        try:
            title_m = re.search(r'<span class="a-size-[^"]*a-text-normal"[^>]*>(.*?)</span>', card_html, re.DOTALL)
            if not title_m:
                title_m = re.search(r"<h2[^>]*>.*?<span[^>]*>(.*?)</span>", card_html, re.DOTALL)
            if not title_m:
                continue
            title = html.unescape(re.sub(r"<[^<]+?>", "", title_m.group(1)).strip())

            price_m = re.search(r'<span class="a-offscreen"[^>]*>(\$[0-9,.]+)</span>', card_html)
            if not price_m:
                price_m = re.search(
                    r'<span class="a-price-whole">([0-9,]+)</span>.*?<span class="a-price-fraction">([0-9]+)</span>',
                    card_html,
                    re.DOTALL,
                )
                price_str = f"${price_m.group(1)}.{price_m.group(2)}" if price_m else ""
            else:
                price_str = price_m.group(1)

            rating_m = re.search(r'<span class="a-icon-alt"[^>]*>([0-9.]+ out of 5 stars)</span>', card_html)
            rating = rating_m.group(1) if rating_m else ""
            reviews_m = re.search(r'<span class="a-size-base s-underline-text"[^>]*>([0-9,]+)</span>', card_html)
            reviews_cnt = int(reviews_m.group(1).replace(",", "")) if reviews_m else None
            price_val = None
            if price_str:
                try:
                    price_val = float(price_str.replace("$", "").replace(",", ""))
                except ValueError:
                    price_val = None
            items.append(
                {
                    "title": title,
                    "url": f"{AMAZON_BASE_URL}dp/{asin}",
                    "asin": asin,
                    "price_text": price_str or None,
                    "price_value": price_val,
                    "currency": "USD" if price_val is not None else None,
                    "rating_value": float(rating.split(" ")[0]) if rating else None,
                    "reviews_count": reviews_cnt,
                    "is_prime": True if "a-icon-prime" in card_html else None,
                    "price_source": "product_page",
                    "source": "amazon",
                }
            )
        except (ValueError, AttributeError):
            continue
        if len(items) >= limit:
            break
    return dedupe_items(items)[:limit]


def _gateway_float(value: Any) -> float | None:
    """将网关数值或带符号价格/评分转为浮点数；区间等无法解析值返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"\s*\$?\s*([0-9]+(?:\.[0-9]+)?)\s*", value.replace(",", ""))
    return float(match.group(1)) if match else None


def _gateway_int(value: Any) -> int | None:
    """将网关整数值转为非负整数；无法解析时返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float) and value.is_integer():
        return int(value) if value >= 0 else None
    if not isinstance(value, str):
        return None
    cleaned = value.strip().replace(",", "")
    return int(cleaned) if cleaned.isdigit() else None


def _normalize_gateway_items(raw_items: List[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    """把外部亚马逊网关条目归一化为闭合输出契约的 11 个字段。"""
    normalized: List[Dict[str, Any]] = []
    for item in raw_items:
        title = str(item.get("title") or "").strip()
        asin = str(item.get("asin") or "").strip() or None
        url = str(item.get("url") or "").strip()
        if not url and asin:
            url = f"{AMAZON_BASE_URL}dp/{asin}"
        if not title or not url:
            continue
        if asin is None:
            asin_match = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})", url)
            asin = asin_match.group(1) if asin_match else None
        raw_price_text = item.get("price_text") if item.get("price_text") is not None else item.get("price")
        price_text = str(raw_price_text).strip() if raw_price_text is not None else ""
        price_value = _gateway_float(item.get("price_value"))
        if price_value is None:
            price_value = _gateway_float(raw_price_text)
        currency = str(item.get("currency") or "").strip() or ("USD" if price_value is not None else None)
        rating_value = _gateway_float(item.get("rating_value"))
        reviews_count = _gateway_int(item.get("reviews_count"))
        raw_prime = item.get("is_prime")
        is_prime = raw_prime if isinstance(raw_prime, bool) else None
        price_source = str(item.get("price_source") or "").strip() or "gateway"
        source = str(item.get("source") or "").strip() or "amazon-gateway"
        normalized.append(
            {
                "title": title,
                "url": url,
                "asin": asin,
                "price_text": price_text or None,
                "price_value": price_value,
                "currency": currency,
                "rating_value": rating_value,
                "reviews_count": reviews_count,
                "is_prime": is_prime,
                "price_source": price_source,
                "source": source,
            }
        )
    return dedupe_items(normalized)[:limit]


def _gateway_channel(query: str, limit: int, timeout: float) -> ChannelResult:
    """外部亚马逊网关通道。"""
    url = os.environ.get("ECOM_AMAZON_SEARCH_URL", "").strip()
    if not url:
        return ChannelResult("amazon-gateway", "unavailable", error="网关未配置")
    try:
        headers = {"Content-Type": "application/json"}
        key = os.environ.get("ECOM_AMAZON_SEARCH_KEY", "").strip()
        if key:
            headers["X-API-Key"] = key
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(url, json={"query": query, "limit": limit}, headers=headers)
            resp.raise_for_status()
            raw_items = result_items(resp.json(), "items", limit, required=("title",))
            items = _normalize_gateway_items(raw_items, limit)
    except (TimeoutError, httpx.TimeoutException) as exc:
        return ChannelResult("amazon-gateway", "timeout", error=str(exc)[:200])
    except ToolInvocationError as exc:
        return ChannelResult("amazon-gateway", "invalid", error=exc.code)
    except Exception as exc:
        return ChannelResult("amazon-gateway", "unavailable", error=str(exc)[:200])
    return ChannelResult("amazon-gateway", "ok" if items else "empty", items=items)


def _page_channel(query: str, limit: int, timeout: float) -> ChannelResult:
    """Amazon 搜索页直采通道。"""
    search_url = f"{AMAZON_BASE_URL}s?k={quote_plus(query)}"
    try:
        with httpx.Client(headers=_HEADERS, timeout=timeout, follow_redirects=True) as client:
            resp = client.get(search_url)
            if resp.status_code == 429:
                return ChannelResult("amazon-page", "rate_limited", error="HTTP 429")
            if resp.status_code in (403, 503):
                return ChannelResult("amazon-page", "blocked", error=f"HTTP {resp.status_code}")
            if resp.status_code != 200:
                return ChannelResult("amazon-page", "unavailable", error=f"HTTP {resp.status_code}")
            if "api-services-support@amazon.com" in resp.text:
                return ChannelResult("amazon-page", "blocked", error="Amazon 反爬页")
            items = _parse_cards(resp.text, limit)
    except (TimeoutError, httpx.TimeoutException) as exc:
        return ChannelResult("amazon-page", "timeout", error=str(exc)[:200])
    except Exception as exc:
        return ChannelResult("amazon-page", "unavailable", error=str(exc)[:200])
    return ChannelResult("amazon-page", "ok" if items else "empty", items=items)


def _serp_channel(
    name: str,
    engine: Callable[..., List[Dict[str, Any]]],
    source: str,
    query: str,
    limit: int,
    timeout: float,
) -> ChannelResult:
    """搜索引擎 ``site:amazon.com`` 二手通道。"""
    try:
        items = _fallback_search_amazon(query, limit=limit, timeout=timeout, engine=engine, source=source)
    except ToolCancelled:
        raise
    except (TimeoutError, httpx.TimeoutException) as exc:
        return ChannelResult(name, "timeout", error=str(exc)[:200])
    except ToolInvocationError as exc:
        return ChannelResult(name, "invalid", error=exc.code)
    except Exception as exc:
        return ChannelResult(name, "unavailable", error=str(exc)[:200])
    return ChannelResult(name, "ok" if items else "empty", items=items)


def search_amazon(
    query: str,
    limit: int = 10,
    timeout: float = 12.0,
) -> List[Dict[str, Any]]:
    """检索 Amazon 平台跨境真实商品定价、ASIN 编码与市场表现。

    Args:
        query: 检索关键词（英文或中文，将自动适配搜索）。
        limit: 返回商品条目上限，默认 10 条。
        timeout: 单通道请求超时时间（秒）。

    Returns:
        结构化亚马逊商品列表；未抓到真实商品时返回空列表 ``[]``。
    """
    clean_query = query.strip()
    if not clean_query:
        return []
    raise_if_cancelled()
    per_channel = min(10.0, max(3.0, float(timeout)))
    specs = [
        ChannelSpec("amazon-gateway", lambda budget: _gateway_channel(clean_query, limit, budget), timeout=per_channel),
        ChannelSpec("amazon-page", lambda budget: _page_channel(clean_query, limit, budget), timeout=per_channel),
        ChannelSpec(
            "amazon-ddg",
            lambda budget: _serp_channel("amazon-ddg", search_duckduckgo_html, "amazon-ddg", clean_query, limit, budget),
            timeout=per_channel,
        ),
        ChannelSpec(
            "amazon-bing",
            lambda budget: _serp_channel("amazon-bing", search_bing_html, "amazon-bing", clean_query, limit, budget),
            timeout=per_channel,
        ),
    ]
    result = degrade(
        "search_amazon",
        specs,
        limit=limit,
        budget_seconds=max(8.0, float(timeout) * 2),
    )
    return result.items


def _amazon_product_url(value: object) -> str | None:
    """只接受 amazon.com 商品详情页链接，拒绝广告跳转与其他站点。

    Args:
        value: 检索结果中的原始链接。

    Returns:
        可核对的目标地址；广告、非 amazon.com 或缺少 ASIN 的链接返回 None。
    """
    url = html.unescape(str(value or "")).strip()
    if not url:
        return None
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if host != "amazon.com" and not host.endswith(".amazon.com"):
        return None
    if "ad_domain=" in url.lower():
        return None
    if not re.search(r"/(?:dp|gp/product)/[A-Z0-9]{10}", parsed.path):
        return None
    return url


def _fallback_search_amazon(
    query: str,
    *,
    limit: int,
    timeout: float,
    engine: Callable[..., List[Dict[str, Any]]],
    source: str,
) -> List[Dict[str, Any]]:
    """用指定搜索引擎的 site:amazon.com 结果构造二手商品条目。

    Args:
        query: 检索关键词。
        limit: 返回条数上限。
        timeout: 单次检索超时秒数。
        engine: 接收 query、limit、timeout、source 的搜索函数。
        source: 结果来源标记。

    Returns:
        归一化后的商品条目；广告、非商品页或缺少标题的条目被丢弃。
    """
    raise_if_cancelled()
    rows = engine(
        f"site:amazon.com {query}",
        limit=max(limit * 2, limit),
        timeout=timeout,
        source=source,
    )
    fallback_items: List[Dict[str, Any]] = []
    for row in rows:
        raise_if_cancelled()
        actual_url = _amazon_product_url(row.get("url"))
        if actual_url is None:
            continue
        clean_title = re.sub(r":\s*Amazon\.com:.*$", "", row.get("title", "")).strip()
        clean_title = re.sub(r"\s*-\s*Amazon\.com.*$", "", clean_title).strip()
        clean_snippet = row.get("snippet", "")

        asin_match = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})", actual_url)
        asin = asin_match.group(1) if asin_match else ""

        price_match = re.search(r"\$([0-9]+(?:\.[0-9]{2})?)", clean_snippet)
        price_str = f"${price_match.group(1)}" if price_match else ""
        price_val = float(price_match.group(1)) if price_match else None

        if not clean_title:
            continue
        fallback_items.append(
            {
                "title": clean_title,
                "url": actual_url,
                "asin": asin or None,
                "price_text": price_str or None,
                "price_value": price_val,
                "currency": "USD" if price_val is not None else None,
                "rating_value": None,
                "reviews_count": None,
                "is_prime": None,
                "price_source": "search_snippet",
                "source": source,
            }
        )
    return dedupe_items(fallback_items)[:limit]


def _fallback_duckduckgo_amazon_search(
    query: str, limit: int = 10, timeout: float = 12.0
) -> List[Dict[str, Any]]:
    """通过 DuckDuckGo ``site:amazon.com`` 提取真实 Amazon 页面，来源标记为二手检索。"""
    return _fallback_search_amazon(
        query,
        limit=limit,
        timeout=timeout,
        engine=search_duckduckgo_html,
        source="amazon-ddg",
    )


def _fallback_bing_amazon_search(
    query: str, limit: int = 10, timeout: float = 12.0
) -> List[Dict[str, Any]]:
    """通过 Bing ``site:amazon.com`` 提取真实 Amazon 页面，来源标记为二手检索。"""
    return _fallback_search_amazon(
        query,
        limit=limit,
        timeout=timeout,
        engine=search_bing_html,
        source="amazon-bing",
    )