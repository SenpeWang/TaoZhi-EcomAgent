"""统一电商商品详情页结构化提取工具（聚合 Amazon 与 1688 平台单品详情解析）。"""

from __future__ import annotations

from typing import Any, Literal

from .amazon_listing import fetch_amazon_listing
from .offer_1688 import fetch_1688_offer_detail


def fetch_product_detail(
    platform: Literal["amazon", "1688"],
    target: str,
    timeout: float = 12.0,
) -> dict[str, Any]:
    """按平台抓取单个商品详情页并归一化为统一闭合结构。"""
    clean_platform = str(platform or "").strip().lower()
    clean_target = str(target or "").strip()
    if not clean_target:
        raise ValueError("target 不能为空")

    if clean_platform == "amazon":
        raw = fetch_amazon_listing(clean_target, timeout=float(timeout))
        return {
            "platform": "amazon",
            "product_id": raw.get("asin"),
            "url": str(raw.get("url") or ""),
            "status": str(raw.get("status") or "error"),
            "title": str(raw.get("title") or ""),
            "brand": raw.get("brand"),
            "shop": None,
            "location": None,
            "price_text": raw.get("price_text"),
            "price_value": raw.get("price_value"),
            "price_tiers": [],
            "currency": raw.get("currency"),
            "moq": None,
            "rating_value": raw.get("rating_value"),
            "reviews_count": raw.get("reviews_count"),
            "is_prime": raw.get("is_prime"),
            "bullet_points": list(raw.get("bullet_points") or []),
            "error": raw.get("error"),
            "error_code": raw.get("error_code"),
        }

    if clean_platform == "1688":
        raw = fetch_1688_offer_detail(clean_target, timeout=float(timeout))
        has_price = bool(raw.get("price_text") or raw.get("price_tiers"))
        return {
            "platform": "1688",
            "product_id": raw.get("offer_id"),
            "url": str(raw.get("url") or clean_target),
            "status": str(raw.get("status") or "error"),
            "title": str(raw.get("title") or ""),
            "brand": None,
            "shop": raw.get("shop"),
            "location": raw.get("location"),
            "price_text": raw.get("price_text"),
            "price_value": None,
            "price_tiers": list(raw.get("price_tiers") or []),
            "currency": "CNY" if has_price else None,
            "moq": raw.get("moq"),
            "rating_value": None,
            "reviews_count": None,
            "is_prime": None,
            "bullet_points": [],
            "error": raw.get("error"),
            "error_code": raw.get("error_code"),
        }

    raise ValueError("platform 仅支持 amazon 或 1688")
