"""1688 源头工厂货源探查工具。

通道降级顺序：外部网关 → 本地 Playwright 采集。
统一由通道执行器处理预算、重试、熔断与结果融合；所有通道均无真实结果时返回空列表，
环境缺失或采集失败时返回稳定故障码。
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import time
from typing import Any, Dict, List

import httpx

from taozhi.config import resolve_runtime_dir
from taozhi.infrastructure.observability.tracing import record_diagnostic
from .channels import ChannelResult, ChannelSpec, degrade
from .outcome import ToolCancelled, ToolInvocationError, is_http_url, raise_if_cancelled

_LOG = logging.getLogger(__name__)


def _run_local_scraper(python_path: str, script_path: str, keyword: str, limit: int, budget: float) -> str:
    """启动本地采集脚本并轮询取消/超时，返回 stdout 文本。"""
    process = subprocess.Popen(
        [python_path, script_path, keyword, "--limit", str(limit)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    deadline = time.monotonic() + min(90.0, max(1.0, budget))
    try:
        while process.poll() is None:
            raise_if_cancelled()
            if time.monotonic() >= deadline:
                process.kill()
                raise TimeoutError("工具执行超时")
            time.sleep(0.1)
        stdout, _stderr = process.communicate()
    finally:
        if process.poll() is None:
            process.kill()
    if process.returncode:
        raise ToolInvocationError("tool.scraper_exit")
    return stdout or ""


def _text(value: Any) -> str | None:
    """把展示型字段归一为非空字符串或 None。"""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _number(value: Any) -> float | None:
    """只接受单一数值；区间、面议等无法解析的文本返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"\s*[¥￥$]?\s*([0-9]+(?:\.[0-9]+)?)\s*元?\s*", value)
    return float(match.group(1)) if match else None


def _integer(value: Any) -> int | None:
    """只接受非负整数或含数字的文本（如“2 件起订”“1000+”）。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float) and value.is_integer():
        return int(value) if value >= 0 else None
    if not isinstance(value, str):
        return None
    match = re.search(r"[0-9]+", value.replace(",", ""))
    return int(match.group(0)) if match else None


def _absolute_url(value: Any) -> str | None:
    """补齐协议相对或省略协议的链接，并拒绝非公网 HTTP(S) 地址。"""
    url = _text(value)
    if not url:
        return None
    if url.startswith("//"):
        url = "https:" + url
    elif "://" not in url and re.match(r"^[A-Za-z0-9.-]+\.[A-Za-z]{2,}(/|$)", url):
        url = "https://" + url
    return url if is_http_url(url) else None


def _normalize_items(payload: object, limit: int, *, source: str) -> List[Dict[str, Any]]:
    """把网关或本地采集载荷归一为固定字段的货源条目。

    Args:
        payload: 采集通道返回的 JSON 载荷，需包含 ``items`` 数组。
        limit: 返回条数上限。
        source: 本条数据实际来自的通道名称。

    Returns:
        固定包含标题、链接、报价、起订量、店铺、销量与来源的条目列表；
        缺标题或缺可核对链接的条目不进入结果。
    """
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise ToolInvocationError("tool.invalid_response")
    cleaned: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = _text(item.get("title"))
        url = _absolute_url(item.get("url"))
        if not title or not url:
            continue
        price_text = _text(item.get("price_text") or item.get("price"))
        price_value = _number(item.get("price_value"))
        if price_value is None:
            price_value = _number(item.get("price"))
        sales_raw = item.get("sales")
        if sales_raw is None:
            sales_raw = item.get("sold")
        cleaned.append(
            {
                "title": title,
                "url": url,
                "price_text": price_text,
                "price_value": price_value,
                "currency": "CNY" if price_value is not None else None,
                "moq": _integer(item.get("moq")),
                "shop": _text(item.get("shop") or item.get("supplier")),
                "sales": _integer(sales_raw),
                "source": source,
            }
        )
        if len(cleaned) >= limit:
            break
    return cleaned


def _parse_local_output(output: str, limit: int) -> List[Dict[str, Any]]:
    """解析本地采集脚本输出的最后一条 JSON 结果。

    Args:
        output: 采集子进程的标准输出文本。
        limit: 返回条数上限。

    Returns:
        归一化后的货源条目；脚本明确返回无结果时为空列表。

    Raises:
        ToolInvocationError: 输出不是预期 JSON、缺少状态或采集失败时抛出稳定故障码。
    """
    for line in reversed(output.splitlines()):
        if not line.lstrip().startswith("{"):
            continue
        try:
            result = json.loads(line)
        except ValueError as exc:
            raise ToolInvocationError("tool.invalid_response") from exc
        if not isinstance(result, dict):
            raise ToolInvocationError("tool.invalid_response")
        state = result.get("state")
        if state == "ok":
            return _normalize_items(result, limit, source="1688-local")
        if state == "empty":
            record_diagnostic("tool.scraper_empty", "fallback", None)
            return []
        _LOG.warning("1688 本地采集失败：%s", str(result.get("note") or "")[:200])
        raise ToolInvocationError("tool.scraper_state")
    raise ToolInvocationError("tool.invalid_response")


def _gateway_channel(keyword: str, limit: int, timeout: float) -> ChannelResult:
    """外部 1688 网关通道。"""
    url = os.environ.get("ECOM_RESEARCH_P1688_URL", "").strip()
    if not url:
        return ChannelResult("1688-gateway", "unavailable", error="网关未配置")
    try:
        headers = {"Content-Type": "application/json"}
        key = os.environ.get("ECOM_RESEARCH_P1688_KEY", "").strip()
        if key:
            headers["X-API-Key"] = key
        with httpx.Client(timeout=min(90.0, timeout)) as client:
            resp = client.post(url, json={"query": keyword, "limit": limit}, headers=headers)
            resp.raise_for_status()
            items = _normalize_items(resp.json(), limit, source="1688-gateway")
    except ToolCancelled:
        raise
    except httpx.HTTPStatusError as exc:
        record_diagnostic("tool.gateway", "fallback", exc, http_status=exc.response.status_code)
        return ChannelResult("1688-gateway", "unavailable", error=f"HTTP {exc.response.status_code}")
    except (TimeoutError, httpx.TimeoutException) as exc:
        return ChannelResult("1688-gateway", "timeout", error=str(exc)[:200])
    except ToolInvocationError as exc:
        return ChannelResult("1688-gateway", "invalid", error=exc.code, error_code=exc.code)
    except Exception as exc:
        return ChannelResult("1688-gateway", "unavailable", error=str(exc)[:200])
    return ChannelResult("1688-gateway", "ok" if items else "empty", items=items)


def _local_channel(keyword: str, limit: int, timeout: float) -> ChannelResult:
    """本地 Playwright 采集通道。"""
    runtime_dir = resolve_runtime_dir()
    python_path = runtime_dir / "scraper-venv/bin/python"
    script_path = runtime_dir / "p1688_mcp/p1688_search.py"
    if not python_path.is_file() or not script_path.is_file():
        return ChannelResult(
            "1688-local",
            "unavailable",
            error="本地采集器未安装",
            error_code="tool.scraper_missing",
        )
    try:
        raise_if_cancelled()
        output = _run_local_scraper(str(python_path), str(script_path), keyword, limit, timeout)
        items = _parse_local_output(output, limit)
    except ToolCancelled:
        raise
    except TimeoutError as exc:
        return ChannelResult("1688-local", "timeout", error=str(exc)[:200])
    except ToolInvocationError as exc:
        return ChannelResult("1688-local", "invalid", error=exc.code, error_code=exc.code)
    except Exception as exc:
        return ChannelResult("1688-local", "unavailable", error=str(exc)[:200])
    return ChannelResult("1688-local", "ok" if items else "empty", items=items)


def search_1688(
    keyword: str,
    limit: int = 20,
    timeout: float = 90.0,
) -> List[Dict[str, Any]]:
    """搜索 1688 批发平台真实货源（优先网关，其次本地 Playwright 抓手）。

    Args:
        keyword: 检索关键词。
        limit: 返回的最大商品条数。
        timeout: 全局超时预算（秒）。

    Returns:
        商品列表，每项固定包含 ``title``、``url``、``price_text``、``price_value``、
        ``currency``、``moq``、``shop``、``sales``、``source``；缺链接的条目被丢弃，
        合法查询未命中时返回空列表。

    Raises:
        ToolInvocationError: 所有通道均失败时抛出稳定故障码。
    """
    budget = max(1.0, float(timeout))
    specs = []
    if os.environ.get("ECOM_RESEARCH_P1688_URL", "").strip():
        specs.append(
            ChannelSpec(
                "1688-gateway",
                lambda remaining: _gateway_channel(keyword, limit, remaining),
                timeout=min(30.0, budget),
                retries=0,
            )
        )
    specs.append(
        ChannelSpec(
            "1688-local",
            lambda remaining: _local_channel(keyword, limit, remaining),
            timeout=budget,
            retries=0,
        )
    )
    result = degrade("search_1688", specs, limit=limit, budget_seconds=budget)
    if result.status == "error":
        raise ToolInvocationError(result.error_code or "tool.channel_unavailable")
    return result.items