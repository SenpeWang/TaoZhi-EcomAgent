"""Lead 黑板与 Team 执行：证据、Team 任务、在跑子智能体与预算计数。"""
from __future__ import annotations

import contextvars
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait as wait_futures
from dataclasses import dataclass
from typing import Any, Dict, List

from opentelemetry import context as otel_context

from taozhi.domain import telemetry
from taozhi.domain.research import (
    EvidenceRecord,
    ResearchBudget,
    ResearchStatus,
    StopReason,
    SubagentTaskSpec,
)

from .evidence import active_evidence
from .hooks import RuntimeHooks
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
)


@dataclass
class RunningSubagent:
    """一个在跑子智能体的线程句柄、中断信号与待转达消息。"""

    future: Future
    cancel_event: threading.Event
    messages: List[str]


def _run_subagent(
    state: Dict[str, Any],
    task: SubagentTaskSpec,
    cancel_event: threading.Event,
    steering_messages: List[str],
    parent_context: Any = None,
) -> Dict[str, Any]:
    """在独立线程上下文执行一个受控子智能体并返回黑板增量。"""
    sub_state: Dict[str, Any] = {
        "current_task": serialize_task(task),
        "job_id": state.get("job_id", ""),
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
        "long_term_memory": list(state["long_term_memory"]),
    }
    token = otel_context.attach(parent_context) if parent_context is not None else None
    try:
        with telemetry.node_span("research.subagent_worker", "AGENT",
                                 {"agent.name": task.role}) as span:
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

    def __init__(self, *, state: Dict[str, Any], budget: ResearchBudget, hooks: RuntimeHooks) -> None:
        """从图状态恢复黑板字段与并发执行器。

        Args:
            state: LangGraph 图状态。
            budget: 本次调研预算。
            hooks: 运行时回调。
        """
        self.state = state
        self.budget = budget
        self.hooks = hooks
        self.work: Dict[str, Any] = {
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
            "working_memory": dict(state["working_memory"]),
            "long_term_memory": list(state["long_term_memory"]),
            "compactions": list(state["compactions"]),
            "context_stats": dict(state["context_stats"]),
        }
        self.team_tasks: Dict[str, SubagentTaskSpec] = {}
        self.running: Dict[str, RunningSubagent] = {}
        self.queued_messages: Dict[str, List[str]] = {}
        self.guard_rejections: List[str] = []
        self.coordinator_calls = int(state.get("coordinator_tool_calls", 0))
        self.task_board = current_task_board()
        self.executor = ThreadPoolExecutor(
            max_workers=budget.max_parallel_subagents,
            thread_name_prefix="research-team",
        )

    def active_evidence(self) -> List[EvidenceRecord]:
        """返回黑板当前有效的证据包。"""
        return active_evidence(self.work)

    def merge(self, delta: Dict[str, Any]) -> None:
        """把子智能体/速答节点返回的增量合并进黑板。"""
        for key in _MERGE_LIST_KEYS:
            value = delta.get(key)
            if isinstance(value, list):
                self.work[key].extend(value)
        for key in _MERGE_VALUE_KEYS:
            if key in delta and delta[key] is not None:
                self.work[key] = delta[key]

    def collect(self) -> None:
        """收取所有已完成的子智能体结果并更新证据与审计。"""
        for task_id, running in list(self.running.items()):
            if not running.future.done():
                continue
            try:
                delta = running.future.result()
            except Exception as exc:
                telemetry.record_diagnostic("workflow.subagent", "failed", exc)
                delta = {}
            self.merge(delta)
            self.running.pop(task_id, None)

    def wait(self, timeout: float) -> None:
        """等待全部在跑子智能体结束（最多 timeout 秒）并收取结果。"""
        if not self.running:
            return
        wait_futures([item.future for item in self.running.values()], timeout=max(0.0, timeout))
        self.collect()

    def dispatch(self, tasks: List[SubagentTaskSpec]) -> None:
        """并发派发子智能体，每项继承父级追踪上下文。"""
        team_context = otel_context.get_current()
        for task in tasks:
            cancel_event = threading.Event()
            messages = list(self.queued_messages.pop(task.task_id, []))
            child_context = contextvars.copy_context()
            future = self.executor.submit(
                child_context.run,
                _run_subagent,
                {**self.state, **self.work},
                task,
                cancel_event,
                messages,
                team_context,
            )
            self.running[task.task_id] = RunningSubagent(future, cancel_event, messages)

    def remaining_seconds(self) -> float:
        """返回本轮剩余时间预算（秒）。"""
        started_at = float(self.state.get("started_at") or time.time())
        return max(1.0, self.budget.timeout_seconds - (time.time() - started_at))

    def close(self) -> None:
        """收敛剩余子智能体并关闭并发执行器。"""
        self.wait(0)
        self.executor.shutdown(wait=False, cancel_futures=True)


__all__ = ["LeadBoard", "RunningSubagent"]