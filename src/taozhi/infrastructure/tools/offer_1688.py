"""1688 商品详情页结构化提取工具（通道级熔断降级 + SSRF 防护抓取）。"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

import httpx

from taozhi.config import resolve_setting
from taozhi.domain.errors import Denied

from .channels import ChannelResult, ChannelSpec, degrade
from .outcome import ToolCancelled, raise_if_cancelled
from .web_scraper import fetch_web_page

_OFFER_ID_RE = re.compile(r"/offer/([0-9]+)\.html", re.IGNORECASE)


def _offer_error(url: str, offer_id: str | None, message: str, code: str) -> dict[str, Any]:
    """构造统一的 1688 详情提取失败回执。"""
    return {
        "offer_id": offer_id,
        "url": url,
        "status": "error",
        "title": "",
        "price_text": None,
        "price_tiers": [],
        "moq": None,
        "shop": None,
        "location": None,
        "error": message,
        "error_code": code,
    }


def _validate_1688_url(url: str) -> tuple[str, str | None]:
    """校验 1688 商品详情链接并提取 offer_id。"""
    clean = str(url or "").strip()
    parsed = urlsplit(clean)
    host = (parsed.hostname or "").lower()
    if host != "1688.com" and not host.endswith(".1688.com"):
        raise Denied("只支持 1688.com 域名的商品详情链接", "INVALID_URL", 400)
    match = _OFFER_ID_RE.search(parsed.path)
    return clean, (match.group(1) if match else None)


def _gateway_detail_channel(
    gateway_url: str, clean_url: str, offer_id: str | None, timeout: float
) -> ChannelResult:
    """经外部 1688 详情网关提取结构化阶梯价与店铺信息。"""
    try:
        headers = {"Content-Type": "application/json"}
        key = str(resolve_setting("p1688_search_key", "ECOM_RESEARCH_P1688_KEY") or "").strip()
        if key:
            headers["X-API-Key"] = key
        with httpx.Client(timeout=float(timeout)) as client:
            resp = client.post(gateway_url, json={"url": clean_url}, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        if isinstance(data, dict) and data.get("title"):
            tiers = [str(x).strip() for x in (data.get("price_tiers") or []) if str(x).strip()]
            moq = data.get("moq")
            item = {
                "offer_id": str(data.get("offer_id") or offer_id or "") or None,
                "url": clean_url,
                "status": "ok",
                "title": str(data.get("title") or "").strip(),
                "price_text": str(data.get("price_text") or "").strip() or None,
                "price_tiers": tiers[:6],
                "moq": int(moq) if isinstance(moq, int) and moq >= 0 else None,
                "shop": str(data.get("shop") or "").strip() or None,
                "location": str(data.get("location") or "").strip() or None,
                "error": None,
                "error_code": None,
            }
            return ChannelResult("1688-detail-gateway", "ok", items=[item])
        return ChannelResult("1688-detail-gateway", "empty")
    except ToolCancelled:
        raise
    except (TimeoutError, httpx.TimeoutException) as exc:
        return ChannelResult("1688-detail-gateway", "timeout", error=str(exc)[:200])
    except Exception as exc:
        return ChannelResult("1688-detail-gateway", "unavailable", error=str(exc)[:200])


def _web_detail_channel(clean_url: str, offer_id: str | None, timeout: float) -> ChannelResult:
    """公网页面抓取兜底解析 1688 详情字段。"""
    page = fetch_web_page(clean_url, max_chars=8000, timeout=float(timeout))
    if page.get("status") != "ok":
        return ChannelResult(
            "1688-detail-web",
            "unavailable",
            error=str(page.get("error") or "1688 详情页抓取失败"),
            error_code=str(page.get("error_code") or "FETCH_FAILED"),
        )
    text = str(page.get("text") or "")
    tiers: list[str] = [
        match.group(0).strip()
        for match in re.finditer(
            r"[¥￥]\s*[0-9]+(?:\.[0-9]{1,2})?(?:\s*[~-]\s*[¥￥]?\s*[0-9]+(?:\.[0-9]{1,2})?)?", text
        )
    ][:6]
    moq_m = re.search(r"([0-9]+)\s*(?:件|个|台|套|双|包)?起批", text)
    moq_val = int(moq_m.group(1)) if moq_m else None
    loc_m = re.search(r"(?:发货地|所在地)[：:\s]*([\u4e00-\u9fff]{2,10}(?:省|市)?)", text)
    item = {
        "offer_id": offer_id,
        "url": str(page.get("url") or clean_url),
        "status": "ok",
        "title": str(page.get("title") or ""),
        "price_text": tiers[0] if tiers else None,
        "price_tiers": tiers,
        "moq": moq_val,
        "shop": None,
        "location": loc_m.group(1) if loc_m else None,
        "error": None,
        "error_code": None,
    }
    return ChannelResult("1688-detail-web", "ok", items=[item])


def fetch_1688_offer_detail(url: str, timeout: float = 12.0) -> dict[str, Any]:
    """抓取 1688 商品详情页的阶梯报价、起订量、供应商与产区信息。"""
    raise_if_cancelled()
    try:
        clean_url, offer_id = _validate_1688_url(url)
    except Denied as exc:
        return _offer_error(str(url or ""), None, exc.message, exc.code)

    budget = max(1.0, float(timeout))
    specs: list[ChannelSpec] = []
    gateway_url = str(
        resolve_setting("p1688_detail_url", "ECOM_RESEARCH_P1688_DETAIL_URL") or ""
    ).strip()
    if gateway_url:
        specs.append(
            ChannelSpec(
                "1688-detail-gateway",
                lambda rem: _gateway_detail_channel(gateway_url, clean_url, offer_id, rem),
                timeout=budget,
            )
        )
    specs.append(
        ChannelSpec(
            "1688-detail-web",
            lambda rem: _web_detail_channel(clean_url, offer_id, rem),
            timeout=budget,
            retries=0,
        )
    )
    res = degrade("fetch_1688_offer_detail", specs, limit=1, budget_seconds=budget)
    if res.status == "ok" and res.items:
        return res.items[0]
    return _offer_error(
        clean_url, offer_id, "1688 详情页抓取失败", res.error_code or "FETCH_FAILED"
    )
