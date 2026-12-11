"""通道级工具降级执行器：预算、重试、熔断、限流、隔离、融合与诊断。"""
from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence, Tuple

import httpx

from taozhi.config import get_settings, resolve_setting
from taozhi.infrastructure.observability.tracing import node_span, record_diagnostic
from .outcome import ToolCancelled, ToolInvocationError, _CANCEL_EVENT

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
    rate_per_second: Optional[float] = None


@dataclass(frozen=True)
class DegradeResult:
    """降级执行结果。"""

    items: List[dict]
    status: ToolStatus
    error_code: str = ""
    channels: Tuple[str, ...] = ()
    partial: bool = False


class _Circuit:
    """线程安全的单通道熔断器（closed / open / single-probe half-open）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.failures = 0
        self.opened_at = 0.0
        self._probe_in_flight = False

    def acquire_call(self, now: float, cooldown: float) -> bool:
        """判断是否允许发起调用；半开期仅允许单个探针通过防止惊群。"""
        with self._lock:
            if not self.opened_at:
                return True
            if (now - self.opened_at) < cooldown or self._probe_in_flight:
                return False
            self._probe_in_flight = True
            return True

    def record_success(self) -> None:
        """成功或真实空结果都视为通道健康并关闭熔断。"""
        with self._lock:
            self.failures = 0
            self.opened_at = 0.0
            self._probe_in_flight = False

    def record_failure(self, now: float, threshold: int) -> None:
        """累计失败，达到阈值或探针失败时保持/打开熔断。"""
        with self._lock:
            self.failures += 1
            was_half_open = self._probe_in_flight
            self._probe_in_flight = False
            if was_half_open or self.failures >= threshold:
                self.opened_at = now

    def release_aborted_probe(self) -> None:
        """若调用未实际完成（例如限流或取消）则释放半开探针占位。"""
        with self._lock:
            self._probe_in_flight = False


class _TokenBucket:
    """线程安全的轻量令牌桶限流器。"""

    def __init__(self, rate_per_second: float) -> None:
        self._lock = threading.Lock()
        self._rate = max(0.2, float(rate_per_second))
        self._capacity = max(2.0, self._rate * 2.0)
        self._tokens = self._capacity
        self._updated = time.monotonic()

    def try_acquire(self, wait_budget: float = 0.0) -> bool:
        """尝试获取一个请求令牌，必要时在短预算内等待。"""
        deadline = time.monotonic() + max(0.0, wait_budget)
        while True:
            with self._lock:
                now = time.monotonic()
                elapsed = max(0.0, now - self._updated)
                self._tokens = min(self._capacity, self._tokens + elapsed * self._rate)
                self._updated = now
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return True
                need_seconds = (1.0 - self._tokens) / self._rate
            if time.monotonic() + need_seconds > deadline:
                return False
            cancel_event = _CANCEL_EVENT.get()
            if cancel_event is not None:
                if cancel_event.wait(need_seconds):
                    raise ToolCancelled("任务已取消")
            else:
                time.sleep(need_seconds)


_CIRCUITS: Dict[str, _Circuit] = {}
_BULKHEADS: Dict[str, threading.BoundedSemaphore] = {}
_RATE_BUCKETS: Dict[str, _TokenBucket] = {}
_LOCK = threading.Lock()


def reset_channels() -> None:
    """清空进程内熔断、限流与并发状态，供测试与进程重启使用。"""
    with _LOCK:
        _CIRCUITS.clear()
        _BULKHEADS.clear()
        _RATE_BUCKETS.clear()


def _circuit(key: str) -> _Circuit:
    """返回指定通道的进程级熔断状态。"""
    with _LOCK:
        return _CIRCUITS.setdefault(key, _Circuit())


def _bulkhead(key: str, limit: int) -> threading.BoundedSemaphore:
    """返回指定通道的并发隔离信号量。"""
    with _LOCK:
        return _BULKHEADS.setdefault(key, threading.BoundedSemaphore(max(1, limit)))


def _bucket(key: str, rate: float) -> _TokenBucket:
    """返回指定通道的令牌桶限流器。"""
    with _LOCK:
        return _RATE_BUCKETS.setdefault(key, _TokenBucket(rate))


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


def _sleep_with_cancel(seconds: float) -> None:
    """可中断的退避等待。"""
    if seconds <= 0:
        return
    cancel_event = _CANCEL_EVENT.get()
    if cancel_event is not None:
        if cancel_event.wait(seconds):
            raise ToolCancelled("任务已取消")
    else:
        time.sleep(seconds)


def degrade(
    tool_name: str,
    specs: Sequence[ChannelSpec],
    *,
    limit: int,
    budget_seconds: float,
) -> DegradeResult:
    """按通道优先级执行降级，返回融合后的条目与降级状态。"""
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
    default_rate = float(getattr(settings, "tool_channel_rate_per_second", 5.0))

    for spec in specs:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            failures.append((spec.name, "tool.timeout"))
            record_diagnostic("tool.timeout", "fallback", None, publish_now=False)
            break
        key = f"{tool_name}:{spec.name}"
        circuit = _circuit(key)
        if not circuit.acquire_call(time.monotonic(), cooldown):
            record_diagnostic("tool.channel_open", "skipped", None, publish_now=False)
            failures.append((spec.name, "tool.channel_open"))
            continue
        bucket = _bucket(key, spec.rate_per_second or default_rate)
        if not bucket.try_acquire(wait_budget=min(0.5, remaining)):
            circuit.release_aborted_probe()
            failures.append((spec.name, "tool.channel_rate_limited"))
            record_diagnostic("tool.channel_rate_limited", "skipped", None, publish_now=False)
            continue
        semaphore = _bulkhead(key, spec.max_concurrency)
        if not semaphore.acquire(blocking=False):
            circuit.release_aborted_probe()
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
                with node_span(
                    "tool.channel_attempt",
                    "TOOL",
                    {"tool.name": tool_name, "tool.channel": spec.name, "tool.attempt": attempt + 1},
                ) as span:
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
                    if span is not None:
                        span.set_attribute("tool.channel_status", result.status)
                if result.status in ("ok", "empty") or result.status not in _TRANSIENT:
                    break
                if attempt < retries:
                    record_diagnostic("tool.channel_retry", "retry", None, publish_now=False)
                    delay = backoff * (2**attempt) * random.uniform(0.75, 1.25)
                    _sleep_with_cancel(min(delay, max(0.0, deadline - time.monotonic())))
        except ToolCancelled:
            circuit.release_aborted_probe()
            raise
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
    url_attr: str = "",
    key_attr: str = "",
) -> ChannelResult:
    """向外部采集网关发起 POST 请求并统一映射异常与空结果状态。"""
    attr_u = url_attr or {
        "ECOM_WEB_SEARCH_URL": "web_search_url",
        "ECOM_RESEARCH_P1688_URL": "p1688_search_url",
        "ECOM_AMAZON_SEARCH_URL": "amazon_search_url",
        "ECOM_RESEARCH_P1688_DETAIL_URL": "p1688_detail_url",
    }.get(url_env, "")
    attr_k = key_attr or {
        "ECOM_WEB_SEARCH_KEY": "web_search_key",
        "ECOM_RESEARCH_P1688_KEY": "p1688_search_key",
        "ECOM_AMAZON_SEARCH_KEY": "amazon_search_key",
    }.get(key_env, "")
    url = str(resolve_setting(attr_u, url_env) if attr_u else "").strip()
    if not url:
        return ChannelResult(channel, "unavailable", error="网关未配置")
    try:
        headers = {"Content-Type": "application/json"}
        key = str(resolve_setting(attr_k, key_env) if attr_k else "").strip()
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
        status: ChannelStatus = "rate_limited" if exc.response.status_code == 429 else "unavailable"
        return ChannelResult(channel, status, error=f"HTTP {exc.response.status_code}")
    except (TimeoutError, httpx.TimeoutException) as exc:
        return ChannelResult(channel, "timeout", error=str(exc)[:200])
    except ToolInvocationError as exc:
        return ChannelResult(channel, "invalid", error=exc.code, error_code=exc.code)
    except Exception as exc:
        return ChannelResult(channel, "unavailable", error=str(exc)[:200])
    return ChannelResult(channel, "ok" if items else "empty", items=items)
