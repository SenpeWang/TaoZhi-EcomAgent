"""市场调研多智能体运行时回调注册表、进度推送与 Steering 状态增量化助手。"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from taozhi.domain import telemetry

from .schemas import AutonomousAgentState


@dataclass
class RuntimeHooks:
    """进程内线程安全运行时回调句柄，不进 LangGraph Checkpoint。"""

    check_cancel_fn: Callable[[], bool] | None = None
    fetch_steering_fn: Callable[[], list[Any]] | None = None
    emit_fn: Callable[[str, int], None] | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _progress: int = 0
    model_call_fn: Callable[[str, dict[str, Any]], None] | None = None
    model_calls: int = 0
    result_delta_fn: Callable[[str], None] | None = None
    result_reset_fn: Callable[[], None] | None = None
    working_memory_fn: Callable[[dict[str, Any]], None] | None = None
    save_recovery_fn: Callable[[dict[str, Any]], None] | None = None

    def model_call_observer(self, role: str) -> Callable[[dict[str, Any]], None]:
        """绑定本次节点角色，供并行子任务分别登记端点调用。"""

        def observe(event: dict[str, Any]) -> None:
            """登记一次模型端点调用事件，并回传给运行时回调。

            Args:
                event: 模型调用事件。
            """
            with self._lock:
                self.model_calls += 1
            if self.model_call_fn is not None:
                self.model_call_fn(role[:128], event)

        return observe


_HOOKS_LOCK = threading.Lock()
_HOOKS_BY_RUN_ID: dict[str, RuntimeHooks] = {}


def register_hooks(run_id: str, hooks: RuntimeHooks) -> None:
    """登记本次图执行的运行时回调对象。"""
    with _HOOKS_LOCK:
        _HOOKS_BY_RUN_ID[run_id] = hooks


def unregister_hooks(run_id: str) -> None:
    """清理已完成或中止的运行时回调对象。"""
    with _HOOKS_LOCK:
        _HOOKS_BY_RUN_ID.pop(run_id, None)


def get_hooks(hook_run_id: str) -> RuntimeHooks:
    """获取本次运行句柄；未找到时返回空操作默认实例。"""
    if not hook_run_id:
        return RuntimeHooks()
    with _HOOKS_LOCK:
        return _HOOKS_BY_RUN_ID.get(hook_run_id) or RuntimeHooks()


def emit_progress(hooks: RuntimeHooks, stage: str, target_pct: int | None = None) -> None:
    """线程安全地单调推进并广播阶段事件。"""
    with hooks._lock:
        if target_pct is not None:
            hooks._progress = max(hooks._progress, min(100, int(target_pct)))
        pct = hooks._progress
    if hooks.emit_fn is not None:
        try:
            hooks.emit_fn(stage, pct)
        except Exception as exc:
            telemetry.record_diagnostic("workflow.progress", "skipped", exc)


def emit_working_memory(hooks: RuntimeHooks, payload: dict[str, Any]) -> None:
    """线程安全地广播工作记忆快照，回调异常只记诊断。"""
    if hooks.working_memory_fn is None:
        return
    with hooks._lock:
        snapshot = dict(payload)
    try:
        hooks.working_memory_fn(snapshot)
    except Exception as exc:
        telemetry.record_diagnostic("workflow.memory", "skipped", exc)


def bump_progress(hooks: RuntimeHooks, delta: int, cap: int, stage: str) -> None:
    """在指定上限内单调递增进度并推送事件。"""
    with hooks._lock:
        if hooks._progress < cap:
            hooks._progress = min(cap, hooks._progress + delta)
        pct = hooks._progress
    if hooks.emit_fn is not None:
        try:
            hooks.emit_fn(stage, pct)
        except Exception as exc:
            telemetry.record_diagnostic("workflow.progress", "skipped", exc)


def is_cancelled(hooks: RuntimeHooks, state_cancelled: bool = False) -> bool:
    """联合检查状态标记与外部实时取消信号。"""
    if state_cancelled or hooks.cancel_event.is_set():
        hooks.cancel_event.set()
        return True
    if hooks.check_cancel_fn is not None:
        try:
            if hooks.check_cancel_fn():
                hooks.cancel_event.set()
                return True
        except Exception as exc:
            telemetry.record_diagnostic("workflow.control", "skipped", exc)
    return False


def normalize_steering_item(item: Any) -> tuple[str, str] | None:
    """统一将干预项归一化为 (event_id, text)。"""
    if isinstance(item, dict):
        text = str(item.get("text") or item.get("input") or "").strip()
        if not text:
            return None
        eid = (
            str(item.get("id") or "").strip()
            or f"str:{hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]}"
        )
        return eid, text
    text = str(item or "").strip()
    if not text:
        return None
    return f"str:{hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]}", text


def collect_new_steering(
    state: AutonomousAgentState, hooks: RuntimeHooks
) -> tuple[list[str], list[str], list[str]]:
    """拉取并按 event_id 幂等去重外部动态干预指令。"""
    existing = list(state.get("steering_inbox") or [])
    seen_ids = set(state.get("steering_event_ids") or [])
    seen_texts = set(existing)
    delta_texts: list[str] = []
    delta_ids: list[str] = []
    if hooks.fetch_steering_fn is not None:
        try:
            remote_items = list(hooks.fetch_steering_fn() or [])
            for raw_item in remote_items:
                norm = normalize_steering_item(raw_item)
                if norm is None:
                    continue
                eid, text = norm
                if eid in seen_ids:
                    continue
                if not isinstance(raw_item, dict) and text in seen_texts:
                    continue
                seen_ids.add(eid)
                seen_texts.add(text)
                delta_texts.append(text)
                delta_ids.append(eid)
        except Exception as exc:
            telemetry.record_diagnostic("workflow.control", "skipped", exc)
            return [], [], existing
    return delta_texts, delta_ids, existing + delta_texts


__all__ = [
    "RuntimeHooks",
    "bump_progress",
    "collect_new_steering",
    "emit_progress",
    "emit_working_memory",
    "get_hooks",
    "is_cancelled",
    "normalize_steering_item",
    "register_hooks",
    "unregister_hooks",
]
