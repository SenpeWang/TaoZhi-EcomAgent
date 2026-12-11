"""通道级工具降级执行器：预算、重试、熔断、隔离、融合与诊断。

一个工具由多个数据通道组成（官方接口、网关、页面抓取、搜索引擎兜底）。
执行器按声明顺序调度，失败通道进入冷却，成功的条目按 URL/ASIN/标题去重融合，
并在返回结果中保留降级来源，供审计与模型判断数据可信度。
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence, Tuple

import httpx

from taozhi.config import get_settings
from taozhi.infrastructure.observability.tracing import record_diagnostic
from .outcome import ToolCancelled, ToolInvocationError

ChannelStatus = Literal["ok", "empty", "blocked", "rate_limited", "timeout", "invalid", "unavailable"]
ToolStatus = Literal["ok", "empty", "error"]

_TRANSIENT = frozenset({"timeout", "rate_limited", "unavailable"})
_DIAGNOSTICS = {
    "blocked": "tool.channel_blocked",
    "rate_limited": "tool.channel_rate_limited",
    "timeout": "tool.timeout",
    "invalid": "tool.invalid_response",
    "unavailable": "tool.channel_unavailable",
}


@dataclass(frozen=True)
class ChannelResult:
    """单个数据通道的执行回执。"""

    channel: str
    status: ChannelStatus
    items: List[dict] = field(default_factory=list)
    elapsed: float = 0.0
    error: str = ""
    error_code: str = ""


@dataclass(frozen=True)
class ChannelSpec:
    """通道声明：调用函数、单次超时与重试策略。"""

    name: str
    call: Callable[[float], ChannelResult]
    timeout: float = 10.0
    retries: Optional[int] = None
    max_concurrency: int = 2


@dataclass(frozen=True)
class DegradeResult:
    """降级执行结果。"""

    items: List[dict]
    status: ToolStatus
    error_code: str = ""
    channels: Tuple[str, ...] = ()
    partial: bool = False


class _Circuit:
    """单通道熔断状态（closed / open）。"""

    def __init__(self) -> None:
        self.failures = 0
        self.opened_at = 0.0

    def allow(self, now: float, cooldown: float) -> bool:
        """判断当前是否允许发起调用。"""
        if not self.opened_at:
            return True
        return (now - self.opened_at) >= cooldown

    def record_success(self) -> None:
        """成功或空结果都视为通道健康。"""
        self.failures = 0
        self.opened_at = 0.0

    def record_failure(self, now: float, threshold: int) -> None:
        """累计失败，达到阈值后打开熔断。"""
        self.failures += 1
        if self.failures >= threshold:
            self.opened_at = now


_CIRCUITS: Dict[str, _Circuit] = {}
_BULKHEADS: Dict[str, threading.BoundedSemaphore] = {}
_LOCK = threading.Lock()


def reset_channels() -> None:
    """清空进程内熔断与并发状态，供测试与进程重启使用。"""
    with _LOCK:
        _CIRCUITS.clear()
        _BULKHEADS.clear()


def _circuit(key: str) -> _Circuit:
    """返回指定通道的进程级熔断状态。"""
    with _LOCK:
        return _CIRCUITS.setdefault(key, _Circuit())


def _bulkhead(key: str, limit: int) -> threading.BoundedSemaphore:
    """返回指定通道的并发隔离信号量。"""
    with _LOCK:
        return _BULKHEADS.setdefault(key, threading.BoundedSemaphore(max(1, limit)))


def _merge(target: List[dict], seen: set[str], items: Sequence[dict]) -> None:
    """按稳定标识去重合并通道条目，保持首次出现顺序。"""
    for item in items:
        if not isinstance(item, dict):
            continue
        key = str(
            item.get("url") or item.get("asin") or item.get("offer_id") or item.get("title") or ""
        ).strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        target.append(item)


def degrade(
    tool_name: str,
    specs: Sequence[ChannelSpec],
    *,
    limit: int,
    budget_seconds: float,
) -> DegradeResult:
    """按通道优先级执行降级，返回融合后的条目与降级状态。

    Args:
        tool_name: 工具名称，用于熔断隔离与诊断。
        specs: 通道声明序列，顺序即优先级。
        limit: 期望返回条目上限。
        budget_seconds: 本次工具调用的全局时间预算（秒）。

    Returns:
        融合后的条目、总体状态、最后错误码、实际尝试的通道与部分成功标记。
    """
    settings = get_settings()
    deadline = time.monotonic() + max(0.0, budget_seconds)
    items: List[dict] = []
    seen: set[str] = set()
    tried: List[str] = []
    failures: List[Tuple[str, str]] = []
    success_seen = False
    cooldown = float(settings.tool_channel_cooldown_seconds)
    threshold = int(settings.tool_channel_failure_threshold)
    backoff = float(settings.tool_channel_backoff_seconds)
    default_retries = int(settings.tool_channel_max_retries)

    for spec in specs:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            failures.append((spec.name, "tool.timeout"))
            record_diagnostic("tool.timeout", "fallback", None, publish_now=False)
            break
        key = f"{tool_name}:{spec.name}"
        circuit = _circuit(key)
        now = time.monotonic()
        if not circuit.allow(now, cooldown):
            record_diagnostic("tool.channel_open", "skipped", None, publish_now=False)
            failures.append((spec.name, "tool.channel_open"))
            continue
        semaphore = _bulkhead(key, spec.max_concurrency)
        if not semaphore.acquire(blocking=False):
            failures.append((spec.name, "tool.channel_unavailable"))
            record_diagnostic("tool.channel_unavailable", "skipped", None, publish_now=False)
            continue
        tried.append(spec.name)
        retries = default_retries if spec.retries is None else max(0, int(spec.retries))
        result: Optional[ChannelResult] = None
        try:
            for attempt in range(retries + 1):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    result = ChannelResult(spec.name, "timeout", error="全局预算耗尽")
                    break
                timeout = max(0.1, min(float(spec.timeout), remaining))
                started = time.perf_counter()
                try:
                    result = spec.call(timeout)
                except ToolCancelled:
                    raise
                except Exception as exc:
                    result = ChannelResult(
                        spec.name,
                        "unavailable",
                        elapsed=round(time.perf_counter() - started, 2),
                        error=str(exc)[:200],
                    )
                if result.status in ("ok", "empty") or result.status not in _TRANSIENT:
                    break
                if attempt < retries:
                    record_diagnostic("tool.channel_retry", "retry", None, publish_now=False)
                    time.sleep(min(backoff * (2**attempt), max(0.0, deadline - time.monotonic())))
        finally:
            semaphore.release()

        assert result is not None
        if result.status in ("ok", "empty"):
            success_seen = True
            circuit.record_success()
        else:
            circuit.record_failure(time.monotonic(), threshold)
            code = result.error_code or _DIAGNOSTICS.get(result.status, "tool.channel_unavailable")
            if not code.startswith("tool.scraper"):
                record_diagnostic(code, "fallback", None, publish_now=False)
            failures.append((spec.name, code))
        if result.status == "ok" and result.items:
            _merge(items, seen, result.items)
            if len(items) >= limit:
                break

    if items:
        return DegradeResult(
            items=items[:limit],
            status="ok",
            channels=tuple(tried),
            partial=bool(failures),
        )
    if success_seen:
        return DegradeResult(
            items=[],
            status="empty",
            channels=tuple(tried),
            partial=bool(failures),
        )
    if failures:
        return DegradeResult(
            items=[],
            status="error",
            error_code=failures[-1][1],
            channels=tuple(tried),
        )
    return DegradeResult(items=[], status="empty", channels=tuple(tried))


def post_gateway_channel(
    channel: str,
    *,
    url_env: str,
    key_env: str,
    payload: Dict[str, Any],
    timeout: float,
    parse_items: Callable[[Any], List[dict]],
) -> ChannelResult:
    """向外部采集网关发起 POST 请求并统一映射异常与空结果状态。"""
    url = os.environ.get(url_env, "").strip()
    if not url:
        return ChannelResult(channel, "unavailable", error="网关未配置")
    try:
        headers = {"Content-Type": "application/json"}
        key = os.environ.get(key_env, "").strip()
        if key:
            headers["X-API-Key"] = key
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            items = parse_items(resp.json())
    except ToolCancelled:
        raise
    except httpx.HTTPStatusError as exc:
        record_diagnostic("tool.gateway", "fallback", exc, http_status=exc.response.status_code)
        return ChannelResult(channel, "unavailable", error=f"HTTP {exc.response.status_code}")
    except (TimeoutError, httpx.TimeoutException) as exc:
        return ChannelResult(channel, "timeout", error=str(exc)[:200])
    except ToolInvocationError as exc:
        return ChannelResult(channel, "invalid", error=exc.code, error_code=exc.code)
    except Exception as exc:
        return ChannelResult(channel, "unavailable", error=str(exc)[:200])
    return ChannelResult(channel, "ok" if items else "empty", items=items)