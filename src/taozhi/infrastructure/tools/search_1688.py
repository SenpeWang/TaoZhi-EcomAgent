"""1688 源头工厂货源探查工具。"""

from __future__ import annotations

import inspect
import json
import logging
import re
import subprocess
from typing import Any

from taozhi.config import resolve_runtime_dir, resolve_setting
from taozhi.infrastructure.observability.tracing import record_diagnostic

from .channels import ChannelResult, ChannelSpec, degrade, post_gateway_channel
from .outcome import ToolCancelled, ToolInvocationError, is_http_url, raise_if_cancelled

_LOG = logging.getLogger(__name__)


def _sanitize_cli_keyword(keyword: str) -> str:
    """清理前导连字符防止被本地采集子进程解析为命令行选项。"""
    cleaned = " ".join(str(keyword or "").split()).lstrip("-").strip()
    if not cleaned:
        raise ValueError("1688 检索关键词不能为空")
    return cleaned


def _run_local_scraper(
    python_path: str, script_path: str, keyword: str, limit: int, budget: float
) -> str:
    """启动本地采集脚本并用流式 communicate 等待完成，消除管道缓冲区死锁。"""
    safe_keyword = _sanitize_cli_keyword(keyword)
    process = subprocess.Popen(
        [python_path, script_path, safe_keyword, "--limit", str(limit)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    deadline_secs = min(90.0, max(1.0, budget))
    step_wait = 0.5
    elapsed = 0.0
    stdout = ""
    stderr = ""
    supports_timeout = "timeout" in inspect.signature(process.communicate).parameters
    try:
        while True:
            raise_if_cancelled()
            remaining = deadline_secs - elapsed
            if remaining <= 0:
                process.kill()
                process.communicate()
                raise TimeoutError("工具执行超时")
            if not supports_timeout or process.poll() is not None:
                stdout, stderr = process.communicate()
                break
            try:
                stdout, stderr = process.communicate(timeout=min(step_wait, remaining))
                break
            except subprocess.TimeoutExpired:
                elapsed += min(step_wait, remaining)
    finally:
        if process.poll() is None:
            process.kill()
            try:
                process.communicate(timeout=1.0)
            except Exception:
                pass
    if process.returncode:
        tail = (stderr or "").strip()[:300]
        if tail:
            _LOG.warning("1688 本地采集子进程异常退出（rc=%s）：%s", process.returncode, tail)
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
    match = re.fullmatch(
        r"\s*[¥￥$]?\s*([0-9]+(?:\.[0-9]+)?)\s*(?:元(?:/[件套个台包])?|起)?\s*", value
    )
    return float(match.group(1)) if match else None


def _integer(value: Any) -> int | None:
    """只接受非负整数或含数字的文本。"""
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


def _normalize_items(payload: object, limit: int, *, source: str) -> list[dict[str, Any]]:
    """把网关或本地采集载荷归一为固定字段的货源条目。"""
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise ToolInvocationError("tool.invalid_response")
    cleaned: list[dict[str, Any]] = []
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


def _parse_local_output(output: str, limit: int) -> list[dict[str, Any]]:
    """解析本地采集脚本输出的最后一条 JSON 结果。"""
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
    return post_gateway_channel(
        "1688-gateway",
        url_env="ECOM_RESEARCH_P1688_URL",
        key_env="ECOM_RESEARCH_P1688_KEY",
        payload={"query": keyword, "limit": limit},
        timeout=min(90.0, timeout),
        parse_items=lambda data: _normalize_items(data, limit, source="1688-gateway"),
    )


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
    query: str,
    limit: int = 20,
    timeout: float = 90.0,
) -> list[dict[str, Any]]:
    """搜索 1688 批发平台真实货源（优先网关，其次本地 Playwright 抓手）。"""
    clean_query = str(query or "").strip()
    if not clean_query:
        return []
    safe_limit = max(1, min(int(limit), 50))
    budget = max(1.0, float(timeout))
    specs = []
    if str(resolve_setting("p1688_search_url", "ECOM_RESEARCH_P1688_URL") or "").strip():
        specs.append(
            ChannelSpec(
                "1688-gateway",
                lambda remaining: _gateway_channel(clean_query, safe_limit, remaining),
                timeout=min(30.0, budget),
                retries=0,
            )
        )
    specs.append(
        ChannelSpec(
            "1688-local",
            lambda remaining: _local_channel(clean_query, safe_limit, remaining),
            timeout=budget,
            retries=0,
        )
    )
    result = degrade("search_1688", specs, limit=safe_limit, budget_seconds=budget)
    if result.status == "error":
        raise ToolInvocationError(result.error_code or "tool.channel_unavailable")
    return result.items
