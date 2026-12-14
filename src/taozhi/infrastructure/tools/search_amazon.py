"""Amazon 全球站跨境商品搜索与结构化提取工具（零虚假兜底）。"""

from __future__ import annotations

import html
import inspect
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import quote_plus, urlsplit

import httpx

from taozhi.config import resolve_setting

from .channels import ChannelResult, ChannelSpec, degrade, post_gateway_channel
from .outcome import (
    ToolCancelled,
    ToolInvocationError,
    dedupe_items,
    raise_if_cancelled,
    result_items,
)
from .search_web import _SerpBlockedError, search_bing_html, search_duckduckgo_html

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


_CURRENCY_SYMBOLS = {"$": "USD", "£": "GBP", "€": "EUR", "¥": "JPY", "￥": "CNY"}
_FOOTER_BOUNDARY = re.compile(
    r'<div[^>]+(?:id="navFooter"|class="[^"]*s-pagination-strip)', re.IGNORECASE
)


def _parse_cards(raw_html: str, limit: int) -> list[dict[str, Any]]:
    """解析 Amazon 搜索页商品卡片，保持属性顺序无关并隔离尾页导航污染。"""
    openings = list(re.finditer(r'<div[^>]*data-component-type="s-search-result"[^>]*>', raw_html))
    items: list[dict[str, Any]] = []
    for index, opening in enumerate(openings):
        asin_match = re.search(r'data-asin="([A-Z0-9]{10})"', opening.group(0))
        if asin_match is None:
            continue
        asin = asin_match.group(1)
        if index + 1 < len(openings):
            end = openings[index + 1].start()
        else:
            footer = _FOOTER_BOUNDARY.search(raw_html, opening.end())
            end = footer.start() if footer else len(raw_html)
        card_html = raw_html[opening.end() : end]
        try:
            title_m = re.search(
                r'<span class="a-size-[^"]*a-text-normal"[^>]*>(.*?)</span>', card_html, re.DOTALL
            )
            if not title_m:
                title_m = re.search(r"<h2[^>]*>.*?<span[^>]*>(.*?)</span>", card_html, re.DOTALL)
            if not title_m:
                continue
            title = html.unescape(re.sub(r"<[^<]+?>", "", title_m.group(1)).strip())

            price_m = re.search(
                r'<span class="a-offscreen"[^>]*>([\$£€¥￥][0-9,.]+)</span>', card_html
            )
            if not price_m:
                price_m = re.search(
                    r'<span class="a-price-whole">([0-9,]+)</span>.*?<span class="a-price-fraction">([0-9]+)</span>',
                    card_html,
                    re.DOTALL,
                )
                price_str = f"${price_m.group(1)}.{price_m.group(2)}" if price_m else ""
            else:
                price_str = price_m.group(1)

            rating_m = re.search(
                r'<span class="a-icon-alt"[^>]*>([0-9.]+ out of 5 stars)</span>', card_html
            )
            rating = rating_m.group(1) if rating_m else ""
            reviews_m = re.search(
                r'<span class="a-size-base s-underline-text"[^>]*>([0-9,]+)</span>', card_html
            )
            reviews_cnt = int(reviews_m.group(1).replace(",", "")) if reviews_m else None
            price_val = None
            currency = None
            if price_str:
                symbol = price_str[0]
                currency = _CURRENCY_SYMBOLS.get(symbol, "USD")
                try:
                    price_val = float(re.sub(r"[^0-9.]", "", price_str))
                except ValueError:
                    price_val = None
                    currency = None
            items.append(
                {
                    "title": title,
                    "url": f"{AMAZON_BASE_URL}dp/{asin}",
                    "asin": asin,
                    "price_text": price_str or None,
                    "price_value": price_val,
                    "currency": currency if price_val is not None else None,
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
    """将网关数值或带符号价格/评分转为浮点数。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"\s*\$?\s*([0-9]+(?:\.[0-9]+)?)\s*", value.replace(",", ""))
    return float(match.group(1)) if match else None


def _gateway_int(value: Any) -> int | None:
    """将网关整数值转为非负整数。"""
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


def _normalize_gateway_items(raw_items: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """把外部亚马逊网关条目归一化为闭合输出契约的 11 个字段。"""
    normalized: list[dict[str, Any]] = []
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
        raw_price_text = (
            item.get("price_text") if item.get("price_text") is not None else item.get("price")
        )
        price_text = str(raw_price_text).strip() if raw_price_text is not None else ""
        price_value = _gateway_float(item.get("price_value"))
        if price_value is None:
            price_value = _gateway_float(raw_price_text)
        currency = str(item.get("currency") or "").strip() or (
            "USD" if price_value is not None else None
        )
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
    return post_gateway_channel(
        "amazon-gateway",
        url_env="ECOM_AMAZON_SEARCH_URL",
        key_env="ECOM_AMAZON_SEARCH_KEY",
        payload={"query": query, "limit": limit},
        timeout=timeout,
        parse_items=lambda data: _normalize_gateway_items(
            result_items(data, "items", limit, required=("title",)),
            limit,
        ),
    )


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
    engine: Callable[..., list[dict[str, Any]]],
    source: str,
    query: str,
    limit: int,
    timeout: float,
) -> ChannelResult:
    """搜索引擎 ``site:amazon.com`` 二手通道。"""
    try:
        items = _fallback_search_amazon(
            query,
            limit=limit,
            timeout=timeout,
            engine=engine,
            source=source,
            raise_on_block=True,
        )
    except ToolCancelled:
        raise
    except _SerpBlockedError as exc:
        status = "rate_limited" if exc.status_code == 429 else "blocked"
        return ChannelResult(name, status, error=str(exc))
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
) -> list[dict[str, Any]]:
    """检索 Amazon 平台跨境真实商品定价、ASIN 编码与市场表现。"""
    clean_query = query.strip()
    if not clean_query:
        return []
    raise_if_cancelled()
    total_budget = max(1.0, float(timeout))
    per_channel = min(total_budget, 10.0)
    specs: list[ChannelSpec] = []
    if str(resolve_setting("amazon_search_url", "ECOM_AMAZON_SEARCH_URL") or "").strip():
        specs.append(
            ChannelSpec(
                "amazon-gateway",
                lambda budget: _gateway_channel(clean_query, limit, budget),
                timeout=per_channel,
            )
        )
    specs.extend(
        [
            ChannelSpec(
                "amazon-page",
                lambda budget: _page_channel(clean_query, limit, budget),
                timeout=per_channel,
            ),
            ChannelSpec(
                "amazon-ddg",
                lambda budget: _serp_channel(
                    "amazon-ddg", search_duckduckgo_html, "amazon-ddg", clean_query, limit, budget
                ),
                timeout=per_channel,
            ),
            ChannelSpec(
                "amazon-bing",
                lambda budget: _serp_channel(
                    "amazon-bing", search_bing_html, "amazon-bing", clean_query, limit, budget
                ),
                timeout=per_channel,
            ),
        ]
    )
    result = degrade(
        "search_amazon",
        specs,
        limit=limit,
        budget_seconds=total_budget,
    )
    if result.status == "error":
        raise ToolInvocationError(result.error_code or "tool.channel_unavailable")
    return result.items


def _amazon_product_url(value: object) -> str | None:
    """只接受 amazon.com 商品详情页链接，拒绝广告跳转与其他站点。"""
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
    engine: Callable[..., list[dict[str, Any]]],
    source: str,
    raise_on_block: bool = False,
) -> list[dict[str, Any]]:
    """用指定搜索引擎的 site:amazon.com 结果构造二手商品条目。"""
    raise_if_cancelled()
    try:
        params = inspect.signature(engine).parameters
    except (TypeError, ValueError):
        params = {}
    extra = {"raise_on_block": True} if (raise_on_block and "raise_on_block" in params) else {}
    rows = engine(
        f"site:amazon.com {query}",
        limit=max(limit * 2, limit),
        timeout=timeout,
        source=source,
        **extra,
    )
    fallback_items: list[dict[str, Any]] = []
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
