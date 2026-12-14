"""实时汇率查询工具：按 ISO 4217 货币代码查询公开汇率并带 1 小时有界缓存。"""

from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict
from typing import Any

import httpx

from taozhi.config import resolve_setting
from taozhi.infrastructure.observability.tracing import record_diagnostic

from .channels import ChannelResult, ChannelSpec, degrade
from .outcome import ToolCancelled, ToolInvocationError, raise_if_cancelled

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_CACHE_TTL_SECONDS = 3600.0
_CACHE_MAX_ENTRIES = 256
_CACHE_LOCK = threading.Lock()
_RATE_CACHE: OrderedDict[tuple[str, str], tuple[float, dict[str, Any]]] = OrderedDict()


def reset_exchange_rate_cache() -> None:
    """清空进程内汇率缓存，供测试重置状态使用。"""
    with _CACHE_LOCK:
        _RATE_CACHE.clear()


def _normalize_code(raw: str, name: str) -> str:
    """校验并标准化三位 ISO 4217 货币代码。"""
    code = str(raw or "").strip().upper()
    if not _CURRENCY_RE.fullmatch(code):
        raise ValueError(f"{name} 必须是 3 位 ISO 货币代码（如 USD、CNY、EUR）")
    return code


def _fetch_open_er_api(base: str, target: str, timeout: float) -> ChannelResult:
    """从 Open Exchange Rates 公开端点获取基准汇率。"""
    override = str(resolve_setting("fx_api_url", "ECOM_FX_API_URL") or "").strip()
    url = override or f"https://open.er-api.com/v6/latest/{base}"
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(url)
            resp.raise_for_status()
            payload = resp.json()
        rates = payload.get("rates") if isinstance(payload, dict) else None
        if not isinstance(rates, dict) or target not in rates:
            return ChannelResult("open-er-api", "empty")
        rate = float(rates[target])
        if rate <= 0:
            return ChannelResult("open-er-api", "invalid")
        item = {
            "base_currency": base,
            "target_currency": target,
            "rate": round(rate, 6),
            "as_of": str(payload.get("time_last_update_utc") or ""),
            "source": "open-er-api",
        }
        return ChannelResult("open-er-api", "ok", items=[item])
    except ToolCancelled:
        raise
    except (TimeoutError, httpx.TimeoutException) as exc:
        return ChannelResult("open-er-api", "timeout", error=str(exc)[:200])
    except Exception as exc:
        return ChannelResult("open-er-api", "unavailable", error=str(exc)[:200])


def _fetch_frankfurter(base: str, target: str, timeout: float) -> ChannelResult:
    """从欧洲央行数据源 Frankfurter API 获取汇率。"""
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(
                "https://api.frankfurter.app/latest", params={"from": base, "to": target}
            )
            resp.raise_for_status()
            payload = resp.json()
        rates = payload.get("rates") if isinstance(payload, dict) else None
        if not isinstance(rates, dict) or target not in rates:
            return ChannelResult("frankfurter-ecb", "empty")
        rate = float(rates[target])
        if rate <= 0:
            return ChannelResult("frankfurter-ecb", "invalid")
        item = {
            "base_currency": base,
            "target_currency": target,
            "rate": round(rate, 6),
            "as_of": str(payload.get("date") or ""),
            "source": "frankfurter-ecb",
        }
        return ChannelResult("frankfurter-ecb", "ok", items=[item])
    except ToolCancelled:
        raise
    except (TimeoutError, httpx.TimeoutException) as exc:
        return ChannelResult("frankfurter-ecb", "timeout", error=str(exc)[:200])
    except Exception as exc:
        return ChannelResult("frankfurter-ecb", "unavailable", error=str(exc)[:200])


def get_exchange_rate(
    base_currency: str = "USD",
    target_currency: str = "CNY",
    timeout: float = 8.0,
) -> dict[str, Any]:
    """查询两种货币的真实参考汇率（不虚构兜底汇率）。"""
    raise_if_cancelled()
    base = _normalize_code(base_currency, "base_currency")
    target = _normalize_code(target_currency, "target_currency")
    if base == target:
        return {
            "base_currency": base,
            "target_currency": target,
            "rate": 1.0,
            "as_of": "identity",
            "source": "identity",
        }

    key = (base, target)
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _RATE_CACHE.get(key)
        if cached and (now - cached[0]) < _CACHE_TTL_SECONDS:
            _RATE_CACHE.move_to_end(key)
            return dict(cached[1])

    budget = max(1.0, min(float(timeout), 30.0))
    specs = [
        ChannelSpec(
            "open-er-api", lambda rem: _fetch_open_er_api(base, target, rem), timeout=budget
        ),
        ChannelSpec(
            "frankfurter-ecb", lambda rem: _fetch_frankfurter(base, target, rem), timeout=budget
        ),
    ]
    res = degrade("get_exchange_rate", specs, limit=1, budget_seconds=budget)
    if res.status == "ok" and res.items:
        result = res.items[0]
        with _CACHE_LOCK:
            _RATE_CACHE[key] = (time.monotonic(), dict(result))
            _RATE_CACHE.move_to_end(key)
            while len(_RATE_CACHE) > _CACHE_MAX_ENTRIES:
                _RATE_CACHE.popitem(last=False)
        return result

    record_diagnostic("tool.channel_unavailable", "failed")
    raise ToolInvocationError("tool.channel_unavailable")
