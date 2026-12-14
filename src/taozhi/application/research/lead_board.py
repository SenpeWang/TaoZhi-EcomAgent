"""Lead 黑板与 Team 执行：证据、Team 任务、在跑子智能体与预算计数。"""

from __future__ import annotations

import contextvars
import threading
import time
from collections.abc import Sequence
from concurrent.futures import Future, wait as wait_futures
from dataclasses import dataclass, field
from typing import Any

from opentelemetry import context as otel_context

from taozhi.config import get_settings
from taozhi.domain import telemetry
from taozhi.domain.research import (
    EvidenceRecord,
    ResearchBudget,
    ResearchStatus,
    StopReason,
    SubagentTaskSpec,
)

from .collaboration import LinkedCancelEvent, MissionBus
from .evidence import active_evidence
from .hooks import RuntimeHooks, emit_progress
from .orchestration import serialize_task
from .subagents import subagent_worker_node
from .task_board import current_task_board

_MERGE_LIST_KEYS = (
    "evidence_pool",
    "audit_trail",
    "artifacts",
    "invalidated_evidence_ids",
    "steering_inbox",
    "steering_event_ids",
)
_MERGE_VALUE_KEYS = (
    "report",
    "outline",
    "system_status",
    "stop_reason",
    "cancelled",
    "decision_reason",
    "coordinator_tool_calls",
)


@dataclass
class RunningSubagent:
    """一个在跑子智能体的线程句柄、中断信号与待转达消息。"""

    future: Future
    cancel_event: threading.Event
    messages: list[str]
    lock: threading.Lock = field(default_factory=threading.Lock)


def _run_subagent(
    state: dict[str, Any],
    task: SubagentTaskSpec,
    cancel_event: Any,
    steering_messages: list[str],
    parent_context: Any = None,
) -> dict[str, Any]:
    """在独立线程上下文执行一个受控子智能体并返回黑板增量。"""
    sub_state: dict[str, Any] = {
        "current_task": serialize_task(task),
        "job_id": state.get("job_id", ""),
        "tenant_id": state.get("tenant_id", "default"),
        "hook_run_id": state.get("hook_run_id", ""),
        "user_query": state.get("user_query", ""),
        "keyword": state.get("keyword", ""),
        "steering_inbox": list(steering_messages),
        "started_at": state.get("started_at", time.time()),
        "timeout_seconds": state.get("timeout_seconds", 180.0),
        "max_subagent_steps": state.get("max_subagent_steps", 3),
        "decision_reason": state.get("decision_reason", ""),
        "cancel_event": cancel_event,
        "steering_messages": steering_messages,
        "steering_lock": state.get("steering_lock"),
        "long_term_memory": list(state["long_term_memory"]),
        "mission_bus": state.get("mission_bus"),
    }
    token = otel_context.attach(parent_context) if parent_context is not None else None
    try:
        with telemetry.node_span(
            "research.subagent_worker", "AGENT", {"agent.name": task.role}
        ) as span:
            delta = subagent_worker_node(sub_state)
            transition = next(iter(delta.get("audit_trail") or []), None)
            if span is not None and isinstance(transition, dict):
                span.set_attribute("agent_id", str(transition.get("agent_id") or ""))
        return delta
    finally:
        if token is not None:
            otel_context.detach(token)


class LeadBoard:
    """Lead 黑板：证据池、Team 任务、在跑子智能体、预算计数与终态。"""

    def __init__(
        self,
        *,
        state: dict[str, Any],
        budget: ResearchBudget,
        hooks: RuntimeHooks,
        join_seconds: float | None = None,
    ) -> None:
        """从图状态恢复黑板字段与子智能体线程状态。

        Args:
            state: LangGraph 图状态。
            budget: 本次调研预算。
            join_seconds: 关闭时等待子智能体退出的秒数；省略时读取 Settings。
            hooks: 运行时回调。
        """
        self.state = state
        self.budget = budget
        self.hooks = hooks
        self.work: dict[str, Any] = {
            "evidence_pool": list(state.get("evidence_pool") or []),
            "invalidated_evidence_ids": list(state.get("invalidated_evidence_ids") or []),
            "audit_trail": list(state.get("audit_trail") or []),
            "steering_inbox": list(state.get("steering_inbox") or []),
            "steering_event_ids": list(state.get("steering_event_ids") or []),
            "outline": list(state.get("outline") or []),
            "artifacts": list(state.get("artifacts") or []),
            "report": str(state.get("report") or ""),
            "system_status": str(state.get("system_status") or ResearchStatus.RUNNING.value),
            "stop_reason": str(state.get("stop_reason") or StopReason.CONTINUE.value),
            "cancelled": bool(state.get("cancelled", False)),
            "decision_reason": str(state.get("decision_reason") or ""),
            "coordinator_tool_calls": int(state.get("coordinator_tool_calls", 0)),
            "working_memory": dict(state["working_memory"]),
            "long_term_memory": list(state["long_term_memory"]),
            "compactions": list(state["compactions"]),
            "context_stats": dict(state["context_stats"]),
        }
        self.team_tasks: dict[str, SubagentTaskSpec] = {}
        self.running: dict[str, RunningSubagent] = {}
        self.queued_messages: dict[str, list[str]] = {}
        self.guard_rejections: list[str] = []
        self.coordinator_calls = int(state.get("coordinator_tool_calls", 0))
        self.task_board = current_task_board()
        self.bus = MissionBus(
            mission_id=str(state.get("job_id") or state.get("hook_run_id") or "mission")
        )
        self._join_seconds = float(
            get_settings().research_subagent_join_seconds if join_seconds is None else join_seconds
        )
        self._threads: dict[str, threading.Thread] = {}

    @property
    def join_seconds(self) -> float:
        """返回关闭时等待子智能体退出的秒数。

        Returns:
            等待秒数。
        """
        return self._join_seconds

    def active_evidence(self) -> list[EvidenceRecord]:
        """返回黑板当前有效的证据包。"""
        return active_evidence(self.work)

    def merge(self, delta: dict[str, Any]) -> None:
        """把子智能体/速答节点返回的增量合并进黑板。"""
        for key in _MERGE_LIST_KEYS:
            value = delta.get(key)
            if isinstance(value, list):
                self.work[key].extend(value)
        for key in _MERGE_VALUE_KEYS:
            if key in delta and delta[key] is not None:
                self.work[key] = delta[key]

    def collect(self) -> list[str]:
        """收取所有已完成的子智能体结果并更新证据与审计，返回本次回收的任务编号列表。"""
        collected: list[str] = []
        for task_id, running in list(self.running.items()):
            if not running.future.done():
                continue
            try:
                delta = running.future.result()
            except Exception as exc:
                telemetry.record_diagnostic("workflow.subagent", "failed", exc)
                delta = {}
            self.merge(delta)
            for ev in delta.get("evidence_pool") or []:
                if isinstance(ev, dict) and ev.get("summary"):
                    self.bus.post(
                        sender=task_id,
                        recipient="*",
                        kind="finding",
                        topic=str(ev.get("channel") or ev.get("role") or "research"),
                        summary=str(ev["summary"])[:300],
                    )
            self.running.pop(task_id, None)
            self._threads.pop(task_id, None)
            collected.append(task_id)
        return collected

    def wait(
        self,
        timeout: float,
        task_ids: Sequence[str] | None = None,
    ) -> tuple[list[str], list[str]]:
        """等待全部或指定在跑子智能体结束（最多 timeout 秒）并收取结果。"""
        if not self.running:
            return [], []
        if task_ids:
            targets = [self.running[tid].future for tid in task_ids if tid in self.running]
        else:
            targets = [item.future for item in self.running.values()]
        if targets:
            wait_futures(targets, timeout=max(0.0, timeout))
        completed = self.collect()
        return completed, sorted(self.running)

    def dispatch(self, tasks: list[SubagentTaskSpec]) -> None:
        """并发派发子智能体，每项运行在带联动取消和协同总线的守护线程并继承追踪上下文。"""
        team_context = otel_context.get_current()
        for task in tasks:
            sub_event = threading.Event()
            linked_cancel = LinkedCancelEvent(
                subagent_event=sub_event,
                mission_event=self.hooks.cancel_event,
                check_fn=self.hooks.check_cancel_fn,
            )
            messages = list(self.queued_messages.pop(task.task_id, []))
            msg_lock = threading.Lock()
            state_snapshot = {
                **self.state,
                **self.work,
                "mission_bus": self.bus,
                "steering_lock": msg_lock,
            }
            future: Future = Future()
            child_context = contextvars.copy_context()
            thread = threading.Thread(
                target=self._run_in_thread,
                args=(
                    state_snapshot,
                    task,
                    linked_cancel,
                    messages,
                    team_context,
                    future,
                    child_context,
                ),
                name=f"research-team-{task.task_id}",
                daemon=True,
            )
            self._threads[task.task_id] = thread
            self.running[task.task_id] = RunningSubagent(future, sub_event, messages, msg_lock)
            thread.start()

    def _run_in_thread(
        self,
        state_snapshot: dict[str, Any],
        task: SubagentTaskSpec,
        cancel_event: Any,
        messages: list[str],
        team_context: Any,
        future: Future,
        child_context: contextvars.Context,
    ) -> None:
        """在守护线程内执行子智能体并把结果交给 Future。"""
        try:
            delta = child_context.run(
                _run_subagent,
                state_snapshot,
                task,
                cancel_event,
                messages,
                team_context,
            )
        except Exception as exc:
            future.set_exception(exc)
        else:
            future.set_result(delta)

    def remaining_seconds(self) -> float:
        """返回本轮剩余时间预算（秒）。"""
        started_at = float(self.state.get("started_at") or time.time())
        return max(1.0, self.budget.timeout_seconds - (time.time() - started_at))

    def close(self) -> None:
        """取消在跑子智能体、有界等待、释放协作总线与共享工作区，并上报未退出任务。"""
        cancelled = sorted(self.running)
        for running in self.running.values():
            running.cancel_event.set()
        self.wait(self._join_seconds)
        abandoned = sorted(self.running)
        for task_id in abandoned:
            self._threads.pop(task_id, None)
        self.running.clear()
        self.bus.close()
        if cancelled:
            emit_progress(self.hooks, f"[system] 已取消 {len(cancelled)} 个在跑子智能体")
        if abandoned:
            emit_progress(
                self.hooks,
                f"[system] {len(abandoned)} 个子智能体在 {self._join_seconds:.1f}s 内未退出："
                f"{'、'.join(abandoned)}",
            )


__all__ = ["LeadBoard", "RunningSubagent"]
