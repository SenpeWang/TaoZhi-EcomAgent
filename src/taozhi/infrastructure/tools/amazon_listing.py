"""Amazon 商品详情页结构化提取工具（基于公网 SSRF 校验与固定 IP 连接）。"""

from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import urlsplit

from taozhi.domain.errors import Denied

from .egress import safe_http_get
from .outcome import ToolCancelled, raise_if_cancelled
from .search_amazon import _CURRENCY_SYMBOLS, _HEADERS, AMAZON_BASE_URL
from .web_scraper import fetch_web_page

_ASIN_RE = re.compile(r"^[A-Z0-9]{10}$", re.IGNORECASE)
_URL_ASIN_RE = re.compile(r"/(?:dp|gp/product)/([A-Z0-9]{10})", re.IGNORECASE)
_HIDDEN_BULLET_SPLIT = re.compile(r"[\n\r•·]+|(?<=[.!?。！？])\s+")


def _resolve_target(asin_or_url: str) -> tuple[str, str]:
    """把 ASIN 或 Amazon 详情链接规范为标准商品详情 URL。"""
    raw = str(asin_or_url or "").strip()
    if _ASIN_RE.fullmatch(raw):
        asin = raw.upper()
        return asin, f"{AMAZON_BASE_URL}dp/{asin}"
    match = _URL_ASIN_RE.search(raw)
    if not match:
        raise ValueError("asin_or_url 必须是 10 位 ASIN 或包含 /dp/<ASIN> 的 Amazon 链接")
    parsed = urlsplit(raw)
    host = (parsed.hostname or "").lower()
    if host != "amazon.com" and not host.endswith(".amazon.com"):
        raise ValueError("只支持 amazon.com 域名的商品详情链接")
    asin = match.group(1).upper()
    return asin, raw


def _extract_bullets(raw_html: str) -> list[str]:
    """从 Amazon 五点描述区块提取卖点列表。"""
    section = re.search(
        r'<div[^>]+id="feature-bullets"[^>]*>(.*?)</div>\s*(?:<div|<script)',
        raw_html,
        re.IGNORECASE | re.DOTALL,
    )
    if not section:
        return []
    items = re.findall(
        r'<span[^>]+class="[^"]*a-list-item[^"]*"[^>]*>(.*?)</span>', section.group(1), re.DOTALL
    )
    out: list[str] = []
    for item in items:
        text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", item))).strip()
        if text and len(text) > 3:
            out.append(text[:300])
        if len(out) >= 6:
            break
    return out


def parse_amazon_listing_html(asin: str, url: str, raw_html: str) -> dict[str, Any]:
    """解析 Amazon 商品详情页 HTML 为固定闭合契约。"""
    title_m = re.search(
        r'<span[^>]+id="productTitle"[^>]*>(.*?)</span>', raw_html, re.IGNORECASE | re.DOTALL
    )
    title = (
        re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", title_m.group(1)))).strip()
        if title_m
        else ""
    )

    brand_m = re.search(
        r'<a[^>]+id="bylineInfo"[^>]*>(.*?)</a>', raw_html, re.IGNORECASE | re.DOTALL
    )
    brand = (
        re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", brand_m.group(1)))).strip()
        if brand_m
        else ""
    )
    brand = re.sub(r"^(?:Visit the |Brand:\s*)", "", brand, flags=re.IGNORECASE).strip()

    price_m = re.search(
        r'<span[^>]+class="[^"]*a-offscreen[^"]*"[^>]*>([\$£€¥￥][0-9,.]+)</span>', raw_html
    )
    price_str = price_m.group(1).strip() if price_m else ""
    price_val = None
    currency = None
    if price_str:
        currency = _CURRENCY_SYMBOLS.get(price_str[0], "USD")
        try:
            price_val = float(re.sub(r"[^0-9.]", "", price_str))
        except ValueError:
            price_val = None
            currency = None

    rating_m = re.search(
        r'<span[^>]+class="[^"]*a-icon-alt[^"]*"[^>]*>([0-9.]+)\s+out of 5 stars</span>', raw_html
    )
    rating_val = float(rating_m.group(1)) if rating_m else None
    reviews_m = re.search(
        r'<span[^>]+id="acrCustomerReviewText"[^>]*>([0-9,]+)\s+ratings?</span>',
        raw_html,
        re.IGNORECASE,
    )
    reviews_cnt = int(reviews_m.group(1).replace(",", "")) if reviews_m else None

    return {
        "asin": asin,
        "url": url,
        "status": "ok" if title else "error",
        "title": title,
        "brand": brand or None,
        "price_text": price_str or None,
        "price_value": price_val,
        "currency": currency,
        "rating_value": rating_val,
        "reviews_count": reviews_cnt,
        "is_prime": True if "a-icon-prime" in raw_html else None,
        "bullet_points": _extract_bullets(raw_html),
        "error": None if title else "未解析到 Amazon 商品标题（可能触发反爬验证）",
        "error_code": None if title else "PARSE_EMPTY",
    }


def fetch_amazon_listing(asin_or_url: str, timeout: float = 12.0) -> dict[str, Any]:
    """抓取并结构化提取单个 Amazon 商品详情页（售价、评分、评论数、品牌与五点卖点）。"""
    raise_if_cancelled()
    asin, url = _resolve_target(asin_or_url)
    try:
        resp = safe_http_get(
            url,
            timeout=float(timeout),
            headers=_HEADERS,
            cancel_check=raise_if_cancelled,
        )
        if (
            not resp.error_code
            and resp.status_code == 200
            and "api-services-support@amazon.com" not in resp.text
        ):
            parsed = parse_amazon_listing_html(asin, resp.url, resp.text)
            if parsed["status"] == "ok":
                return parsed
    except ToolCancelled:
        raise
    except Denied as exc:
        return {
            "asin": asin,
            "url": url,
            "status": "error",
            "title": "",
            "brand": None,
            "price_text": None,
            "price_value": None,
            "currency": None,
            "rating_value": None,
            "reviews_count": None,
            "is_prime": None,
            "bullet_points": [],
            "error": exc.message,
            "error_code": exc.code,
        }
    except Exception:
        pass

    page = fetch_web_page(url, max_chars=8000, timeout=float(timeout))
    if page.get("status") != "ok":
        return {
            "asin": asin,
            "url": url,
            "status": "error",
            "title": "",
            "brand": None,
            "price_text": None,
            "price_value": None,
            "currency": None,
            "rating_value": None,
            "reviews_count": None,
            "is_prime": None,
            "bullet_points": [],
            "error": page.get("error") or "Amazon 商品页抓取失败",
            "error_code": page.get("error_code") or "FETCH_FAILED",
        }
    text = str(page.get("text") or "")
    price_m = re.search(r"([\$£€¥￥][0-9]+(?:\.[0-9]{1,2})?)", text)
    price_str = price_m.group(1) if price_m else ""
    price_val = float(re.sub(r"[^0-9.]", "", price_str)) if price_str else None
    bullets = [
        part.strip()[:300] for part in _HIDDEN_BULLET_SPLIT.split(text) if len(part.strip()) > 10
    ][:5]
    return {
        "asin": asin,
        "url": str(page.get("url") or url),
        "status": "ok",
        "title": str(page.get("title") or ""),
        "brand": None,
        "price_text": price_str or None,
        "price_value": price_val,
        "currency": _CURRENCY_SYMBOLS.get(price_str[0], "USD")
        if price_val is not None and price_str
        else None,
        "rating_value": None,
        "reviews_count": None,
        "is_prime": None,
        "bullet_points": bullets,
        "error": None,
        "error_code": None,
    }
