"""受控科研工具结构化执行器（Infrastructure Layer）。

将公网检索、网页深抓、1688 货源、Amazon 对标及 MCP 工具统一包装为结构化 ToolOutcome，
显式区分 ok / empty / error / timeout / cancelled，使用有界共享线程池执行限时调度，
并对返回给智能体上下文的文本实施安全截断与异常隔离。
"""

from __future__ import annotations

import atexit
import inspect
import json
import logging
import re
import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from contextlib import ExitStack
from contextvars import ContextVar
from typing import Any

import httpx
from opentelemetry import context as otel_context

from taozhi.domain.tool_context import (
    current_mission_tool_cache,
    current_tool_principal,
    current_workspace_root,
    use_mission_tool_cache,
    use_tool_principal,
    use_workspace_root,
)
from taozhi.domain.tool_result import ToolOutcome, ToolStatus
from taozhi.domain.trace_diagnostic import CATALOG

from .truncate import truncate_text

_LOG = logging.getLogger(__name__)
_CANCEL_EVENT: ContextVar[threading.Event | None] = ContextVar("taozhi_tool_cancel", default=None)


class ToolCancelled(RuntimeError):
    """工具执行收到任务取消信号时抛出的协作式中断。"""


def raise_if_cancelled() -> None:
    """在工具长循环中检查取消信号，命中时抛出 :class:`ToolCancelled`。"""
    event = _CANCEL_EVENT.get()
    if event is not None and event.is_set():
        raise ToolCancelled("任务已取消")


_POOL_LOCK = threading.Lock()
_TOOL_POOL: ThreadPoolExecutor | None = None
_SCRAPE_POOL: ThreadPoolExecutor | None = None
_HEAVY_TOOLS = frozenset(
    {
        "fetch_web_page",
        "search_1688",
        "search_amazon",
        "fetch_product_detail",
    }
)


class ToolInvocationError(RuntimeError):
    """采集通道不可用或协议错误，仅携带可展示的内部故障码。"""

    def __init__(self, code: str, *, category: str = "upstream", retryable: bool = True):
        self.code = code
        self.category = category
        self.retryable = retryable
        super().__init__(CATALOG[code][1] if code in CATALOG else code)


_INTERNAL_ERROR_TYPES = frozenset({"ToolInvocationError", "_McpToolCallError"})


def error_reason_text(exc: BaseException) -> str:
    """把异常转换为面向模型与报告的稳定错误文案。"""
    name = type(exc).__name__
    message = str(exc).strip() or name
    if name in _INTERNAL_ERROR_TYPES or name.startswith("_Mcp"):
        return message
    return f"{name}: {message}"


_HTTP_URL = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)


def is_http_url(value: object) -> bool:
    """判断值是否为绝对 http/https URL。"""
    return isinstance(value, str) and bool(_HTTP_URL.match(value.strip()))


def dedupe_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按 URL（无 URL 时按标题）去重并保持首次出现顺序。"""
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for item in items:
        key = str(item.get("url") or "").strip().lower()
        if not key:
            key = " ".join(str(item.get("title") or "").split()).lower()
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def result_items(
    payload: object,
    field: str,
    limit: int,
    *,
    required: tuple[str, ...] = ("title",),
    url_required: bool = False,
) -> list:
    """读取真实采集结果，校验必填字段与 URL 格式，区分空结果和格式异常。"""
    items = payload.get(field) if isinstance(payload, dict) else None
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise ToolInvocationError("tool.invalid_response", category="validation", retryable=False)
    for item in items:
        for key in required:
            if not isinstance(item.get(key), str) or not item[key].strip():
                raise ToolInvocationError(
                    "tool.invalid_response", category="validation", retryable=False
                )
        if url_required and not is_http_url(item.get("url")):
            raise ToolInvocationError(
                "tool.invalid_response", category="validation", retryable=False
            )
    return items[:limit]


def _get_tool_pool() -> ThreadPoolExecutor:
    """懒加载并复用轻量/常规工具线程池，避免频繁建删线程。"""
    global _TOOL_POOL
    with _POOL_LOCK:
        if _TOOL_POOL is None:
            _TOOL_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="taozhi-tool")
        return _TOOL_POOL


def _get_scrape_pool() -> ThreadPoolExecutor:
    """懒加载并复用外部抓取/采集专用隔离线程池，防止慢网页阻塞轻量工具。"""
    global _SCRAPE_POOL
    with _POOL_LOCK:
        if _SCRAPE_POOL is None:
            _SCRAPE_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="taozhi-scrape")
        return _SCRAPE_POOL


def _shutdown_tool_pool() -> None:
    """进程退出时非阻塞关闭共享工具线程池。"""
    global _TOOL_POOL, _SCRAPE_POOL
    with _POOL_LOCK:
        for pool_attr in ("_TOOL_POOL", "_SCRAPE_POOL"):
            pool = globals().get(pool_attr)
            if pool is not None:
                try:
                    pool.shutdown(wait=False, cancel_futures=True)
                except Exception as exc:
                    _LOG.debug("关闭共享工具线程池异常: %s", exc)
                globals()[pool_attr] = None


atexit.register(_shutdown_tool_pool)


def _accepts_timeout(fn: Callable[..., Any]) -> bool:
    """判断可调用对象是否声明了 timeout 参数。"""
    try:
        sig = inspect.signature(fn)
        return "timeout" in sig.parameters
    except (TypeError, ValueError):
        return False


def clamp_timeout_args(
    args: dict[str, Any],
    *,
    remaining_seconds: float | None,
    inject_timeout: bool = True,
) -> dict[str, Any]:
    """将请求参数中的超时字段裁剪或注入为剩余全局时间预算范围内的安全上限。"""
    call_args = dict(args)
    if remaining_seconds is None or not inject_timeout:
        return call_args
    budget = max(0.5, float(remaining_seconds))
    requested = call_args.get("timeout")
    call_args["timeout"] = budget if requested is None else min(float(requested), budget)
    return call_args


def _is_empty_dict_payload(raw: dict[str, Any]) -> tuple[bool, str]:
    """判定字典型返回值是否实质为空结果（例如业务未命中或指标无数据行）。"""
    if raw.get("available") is False:
        reason = str(raw.get("message") or raw.get("reason") or "未找到匹配的业务记录")
        return True, reason
    if (
        isinstance(raw.get("rows"), list)
        and raw.get("row_count") == 0
        and not raw.get("metric_key")
    ):
        return True, "未匹配到符合条件的经营指标"
    return False, ""


def normalize_tool_result(
    tool_name: str,
    raw: Any,
    elapsed: float,
    *,
    preview_chars: int = 3200,
) -> ToolOutcome:
    """将原始工具返回值归一化为结构化 ToolOutcome。"""
    if isinstance(raw, list):
        items = [x for x in raw if isinstance(x, dict)]
        if not items and raw:
            items = [{"value": str(x)} for x in raw]
        status: ToolStatus = "ok" if items else "empty"
        serialized = json.dumps(items[:20], ensure_ascii=False, indent=2)
        trunc = truncate_text(serialized, max_bytes=preview_chars)
        return ToolOutcome(
            tool_name=tool_name,
            status=status,
            dispatched=True,
            items=items,
            text_preview=trunc.content,
            data_count=len(items),
            elapsed=elapsed,
            truncated=trunc.truncated,
        )

    if isinstance(raw, dict):
        if raw.get("error") or raw.get("status") == "error":
            err_msg = str(raw.get("error") or raw.get("text") or "工具返回错误")
            err_code = str(raw.get("error_code") or "tool.error")
            trunc = truncate_text(
                json.dumps(raw, ensure_ascii=False, indent=2), max_bytes=preview_chars
            )
            return ToolOutcome(
                tool_name=tool_name,
                status="error",
                dispatched=True,
                items=[],
                text_preview=trunc.content,
                data_count=0,
                elapsed=elapsed,
                error_reason=err_msg,
                error_code=err_code,
                error_category=str(raw.get("error_category") or "upstream"),
                retryable=bool(raw.get("retryable", False)),
                truncated=trunc.truncated,
            )
        is_empty, empty_reason = _is_empty_dict_payload(raw)
        if is_empty:
            trunc = truncate_text(
                json.dumps(raw, ensure_ascii=False, indent=2), max_bytes=preview_chars
            )
            return ToolOutcome(
                tool_name=tool_name,
                status="empty",
                dispatched=True,
                items=[],
                text_preview=trunc.content,
                data_count=0,
                elapsed=elapsed,
                error_reason=empty_reason,
                truncated=trunc.truncated,
            )
        content = str(raw.get("content") or raw.get("text") or "")
        status = "ok" if (content.strip() or len(raw) > 0) else "empty"
        trunc = truncate_text(
            json.dumps(raw, ensure_ascii=False, indent=2), max_bytes=preview_chars
        )
        return ToolOutcome(
            tool_name=tool_name,
            status=status,
            dispatched=True,
            items=[raw] if status == "ok" else [],
            text_preview=trunc.content,
            data_count=1 if status == "ok" else 0,
            elapsed=elapsed,
            truncated=trunc.truncated,
        )

    return ToolOutcome(tool_name=tool_name, status="empty", dispatched=True, elapsed=elapsed)


def _is_heavy_tool(tool_name: str) -> bool:
    """优先查询 MCP 声明式注册表判定是否为重抓取工具。"""
    try:
        from taozhi.infrastructure.mcp.registry import is_heavy_tool

        return is_heavy_tool(tool_name)
    except Exception:
        return tool_name in _HEAVY_TOOLS


def _run_single_attempt(
    tool_name: str,
    fn: Callable[..., Any],
    kwargs: dict[str, Any],
    *,
    remaining_seconds: float | None,
    cancel_event: threading.Event | None,
    preview_chars: int,
    read_only: bool,
    idempotency_key: str,
    attempt: int,
) -> ToolOutcome:
    """执行单次受控工具调用并按副作用语义归一化回执。"""
    call_kwargs = clamp_timeout_args(
        kwargs, remaining_seconds=remaining_seconds, inject_timeout=_accepts_timeout(fn)
    )
    t0 = time.perf_counter()
    dispatched = False
    try:
        if remaining_seconds is not None:
            wait_limit = max(0.5, float(remaining_seconds))
            trace_context = otel_context.get_current()
            principal = current_tool_principal()
            workspace_root = current_workspace_root()
            mission_cache = current_mission_tool_cache()

            def invoke_in_trace():
                """在工具线程池内只显式继承追踪上下文与受控工具上下文。"""
                otel_token = otel_context.attach(trace_context)
                cancel_token = _CANCEL_EVENT.set(cancel_event)
                try:
                    with ExitStack() as stack:
                        if principal is not None:
                            stack.enter_context(use_tool_principal(principal))
                        if workspace_root is not None:
                            stack.enter_context(use_workspace_root(workspace_root))
                        if mission_cache is not None:
                            stack.enter_context(use_mission_tool_cache(mission_cache))
                        return fn(**call_kwargs)
                finally:
                    _CANCEL_EVENT.reset(cancel_token)
                    otel_context.detach(otel_token)

            pool = _get_scrape_pool() if _is_heavy_tool(tool_name) else _get_tool_pool()
            fut = pool.submit(invoke_in_trace)
            try:
                raw = fut.result(timeout=wait_limit)
            finally:
                if not fut.done():
                    fut.cancel()
                dispatched = not fut.cancelled()
        else:
            dispatched = True
            cancel_token = _CANCEL_EVENT.set(cancel_event)
            try:
                raw = fn(**call_kwargs)
            finally:
                _CANCEL_EVENT.reset(cancel_token)
    except ToolCancelled as exc:
        return ToolOutcome(
            tool_name=tool_name,
            status="cancelled",
            dispatched=dispatched,
            elapsed=round(time.perf_counter() - t0, 2),
            error_reason=str(exc) or "任务已取消",
            error_code="tool.cancelled",
            error_category="cancelled",
            retryable=False,
            attempts=attempt,
            idempotency_key=idempotency_key,
        )
    except (
        TimeoutError,
        FuturesTimeoutError,
        subprocess.TimeoutExpired,
        httpx.TimeoutException,
    ) as exc:
        if not read_only and dispatched:
            can_retry_write = bool(idempotency_key)
            return ToolOutcome(
                tool_name=tool_name,
                status="unknown",
                dispatched=True,
                elapsed=round(time.perf_counter() - t0, 2),
                error_reason=f"写操作超时（未收到回执，服务端可能已生效）: {exc}",
                error_code="tool.write_timeout_unknown",
                error_category="unknown",
                retryable=can_retry_write,
                attempts=attempt,
                idempotency_key=idempotency_key,
            )
        return ToolOutcome(
            tool_name=tool_name,
            status="timeout",
            dispatched=dispatched,
            elapsed=round(time.perf_counter() - t0, 2),
            error_reason=f"工具执行超时: {exc}",
            error_code="tool.timeout",
            error_category="timeout",
            retryable=read_only or bool(idempotency_key),
            attempts=attempt,
            idempotency_key=idempotency_key,
        )
    except Exception as exc:
        code = str(getattr(exc, "code", "") or getattr(exc, "error_code", "") or "tool.error")
        category = str(
            getattr(exc, "category", "") or getattr(exc, "error_category", "") or "internal"
        )
        raw_retryable = bool(getattr(exc, "retryable", False))
        retryable = raw_retryable and (read_only or bool(idempotency_key))
        return ToolOutcome(
            tool_name=tool_name,
            status="error",
            dispatched=dispatched,
            elapsed=round(time.perf_counter() - t0, 2),
            error_reason=error_reason_text(exc),
            error_code=code,
            error_category=category,
            retryable=retryable,
            attempts=attempt,
            idempotency_key=idempotency_key,
        )

    elapsed = round(time.perf_counter() - t0, 2)
    if cancel_event is not None and cancel_event.is_set():
        return ToolOutcome(
            tool_name=tool_name,
            status="cancelled",
            dispatched=dispatched,
            elapsed=elapsed,
            error_reason="工具执行期间收到任务取消请求",
            error_code="tool.cancelled",
            error_category="cancelled",
            retryable=False,
            attempts=attempt,
            idempotency_key=idempotency_key,
        )

    outcome = normalize_tool_result(tool_name, raw, elapsed, preview_chars=preview_chars)
    if attempt == 1 and not idempotency_key:
        return outcome
    return ToolOutcome(
        tool_name=outcome.tool_name,
        status=outcome.status,
        dispatched=outcome.dispatched,
        items=outcome.items,
        text_preview=outcome.text_preview,
        data_count=outcome.data_count,
        elapsed=outcome.elapsed,
        error_reason=outcome.error_reason,
        error_code=outcome.error_code,
        error_category=outcome.error_category,
        retryable=outcome.retryable,
        channel_used=outcome.channel_used,
        truncated=outcome.truncated,
        artifact_path=outcome.artifact_path,
        cache_hit=outcome.cache_hit,
        attempts=attempt,
        idempotency_key=idempotency_key,
    )


def execute_tool_with_outcome(
    tool_name: str,
    fn: Callable[..., Any],
    kwargs: dict[str, Any],
    *,
    remaining_seconds: float | None = None,
    cancel_event: threading.Event | None = None,
    preview_chars: int = 3200,
    read_only: bool = True,
    max_retries: int = 0,
    idempotency_key: str = "",
) -> ToolOutcome:
    """按工具副作用登记策略执行受控调用：只读或带稳定业务幂等键可重试，无幂等键写操作只执行一次并标 unknown。"""
    if cancel_event is not None and cancel_event.is_set():
        return ToolOutcome(
            tool_name=tool_name,
            status="cancelled",
            dispatched=False,
            error_reason="任务已被取消，跳过工具执行",
            error_code="tool.cancelled",
            error_category="cancelled",
            retryable=False,
            attempts=0,
            idempotency_key=idempotency_key,
        )

    if remaining_seconds is not None and remaining_seconds <= 0:
        return ToolOutcome(
            tool_name=tool_name,
            status="timeout",
            dispatched=False,
            error_reason="全局剩余时间预算耗尽，跳过工具执行",
            error_code="tool.timeout",
            error_category="timeout",
            retryable=False,
            attempts=0,
            idempotency_key=idempotency_key,
        )

    effective_retries = max(0, int(max_retries)) if (read_only or bool(idempotency_key)) else 0
    started_at = time.monotonic()
    last_outcome: ToolOutcome | None = None

    for attempt in range(1, effective_retries + 2):
        if cancel_event is not None and cancel_event.is_set():
            break
        attempt_remaining = remaining_seconds
        if remaining_seconds is not None:
            attempt_remaining = remaining_seconds - (time.monotonic() - started_at)
            if attempt_remaining <= 0:
                break
        last_outcome = _run_single_attempt(
            tool_name,
            fn,
            kwargs,
            remaining_seconds=attempt_remaining,
            cancel_event=cancel_event,
            preview_chars=preview_chars,
            read_only=read_only,
            idempotency_key=idempotency_key,
            attempt=attempt,
        )
        if last_outcome.status in ("ok", "empty", "cancelled"):
            return last_outcome
        if not last_outcome.retryable:
            return last_outcome

    assert last_outcome is not None
    if last_outcome.status == "unknown":
        return ToolOutcome(
            tool_name=last_outcome.tool_name,
            status="unknown",
            dispatched=last_outcome.dispatched,
            elapsed=round(time.monotonic() - started_at, 2),
            error_reason=last_outcome.error_reason,
            error_code=last_outcome.error_code,
            error_category=last_outcome.error_category,
            retryable=False,
            attempts=last_outcome.attempts,
            idempotency_key=idempotency_key,
        )
    return last_outcome
