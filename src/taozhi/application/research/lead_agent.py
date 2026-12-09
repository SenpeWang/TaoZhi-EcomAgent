"""调研 Lead Agent：原生 Team 工具调用循环。

Lead 负责理解 Mission、创建 Team 任务、派发/等待子智能体、吸收证据并收敛交付。
turn 循环、预算、事件与工具派发统一由 ``AgentHarness`` 负责；本模块只做策略：
本轮上下文准备、原生工具调用与终态收敛。
"""
from __future__ import annotations

import time
from typing import Any, Dict

from taozhi.application.agent.contracts import AgentStop
from taozhi.application.agent.harness import AgentHarness
from taozhi.config import get_settings
from taozhi.domain.agent_catalog import agent_display_name
from taozhi.domain.ai.types import Context, Message, ToolResultMessage, UserMessage
from taozhi.domain.disclosure_guard import refusal_for_disclosure_request
from taozhi.domain.interfaces.model_runtime import get_model_runtime
from taozhi.domain.research import (
    AgentRunState,
    ResearchBudget,
    ResearchStatus,
    StopReason,
    evaluate_hard_stop,
)

from .hooks import emit_progress, get_hooks, is_cancelled
from .lead_actions import TeamActions, run_synthesizer
from .lead_board import LeadBoard
from .lead_context import prepare_lead_turn
from .schemas import AutonomousAgentState

_LAST_ACTION_LIMIT = 600


def _disclosure_refusal_delta(state: AutonomousAgentState, refusal: str) -> Dict[str, Any]:
    """构造越权外泄请求的确定性拒绝交付增量。

    Args:
        state: 图状态。
        refusal: 领域策略给出的拒绝报告正文。

    Returns:
        含报告、审计轨迹与终态的黑板增量。
    """
    hooks = get_hooks(state.get("hook_run_id", ""))
    keyword = str(state.get("keyword") or "")
    emit_progress(hooks, "[agent_end] 请求涉及越权外泄，已按访问控制直接拒绝", 100)
    transition = {
        "agent_id": f"refusal_{state.get('job_id') or 'task'}",
        "role": "research.synthesizer",
        "task_id": "",
        "agent_type": "synthesizer",
        "state_from": AgentRunState.SYNTHESIZING.value,
        "state_to": AgentRunState.COMPLETED.value,
        "decision_reason": "命中越权外泄拒绝策略，未派发工具与模型调用",
        "tools": [],
        "elapsed": 0.0,
        "scratch_files": [],
    }
    return {
        "report": refusal,
        "outline": [keyword] if keyword else [],
        "audit_trail": [transition],
        "artifacts": [],
        "system_status": ResearchStatus.COMPLETED.value,
        "stop_reason": StopReason.COMPLETED.value,
        "decision_reason": "越权外泄请求确定性拒绝",
    }


class _LeadLoop:
    """一次 Lead 运行的策略：轮前预算、上下文准备与终态收敛。"""

    def __init__(self, state: AutonomousAgentState) -> None:
        """从图状态恢复预算、黑板与 Team 工具集合。"""
        self.state = state
        self.hooks = get_hooks(state.get("hook_run_id", ""))
        self.keyword = str(state.get("keyword") or "")
        self.query = str(state.get("user_query") or self.keyword)
        self.started_at = float(state.get("started_at") or time.time())
        self.budget = ResearchBudget(
            max_turns=int(state.get("max_turns", 5)),
            max_parallel_subagents=int(state.get("max_parallel_subagents", 4)),
            max_subagent_steps=int(state.get("max_subagent_steps", 3)),
            max_coordinator_tool_calls=int(state.get("max_coordinator_tool_calls", 2)),
            timeout_seconds=float(state.get("timeout_seconds", 180.0)),
        )
        self.settings = get_settings()
        self.board = LeadBoard(state=state, budget=self.budget, hooks=self.hooks)
        self.actions = TeamActions(
            board=self.board,
            state=state,
            hooks=self.hooks,
            budget=self.budget,
            started_at=self.started_at,
            keyword=self.keyword,
            settings=self.settings,
        )
        self.tools = self.actions.tools()
        self.tool_specs = tuple(tool.spec for tool in self.tools)
        self.harness = AgentHarness()
        self.turn = 0
        self.halt: Any = None

    def before_turn(self, turn: int, agent: Any) -> AgentStop | None:
        """每轮开始前评估交付完成状态、取消与硬停止预算。"""
        del agent
        self.turn = turn
        if self.actions.finished:
            return AgentStop.FINISHED
        cancelled = is_cancelled(self.hooks, bool(self.board.work.get("cancelled")))
        elapsed = max(0.0, time.time() - self.started_at)
        hard_stop = evaluate_hard_stop(
            turn=turn,
            elapsed_seconds=elapsed,
            cancelled=cancelled,
            has_report=bool(self.board.work.get("report")),
            evidence_count=len(self.board.active_evidence()),
            budget=self.budget,
        )
        if not hard_stop.should_stop:
            return None
        self.halt = hard_stop
        self.board.work.update({
            "turn_count": turn,
            "decision_reason": hard_stop.rationale,
            "system_status": hard_stop.system_status,
            "stop_reason": hard_stop.stop_reason.value,
            "cancelled": cancelled,
        })
        return AgentStop.HALTED

    def turn_context(self, turn: int, messages: tuple[Message, ...]) -> Context:
        """压缩证据、渲染协调提示词并携带上一动作结果构造本轮上下文。"""
        self.turn = turn
        view = prepare_lead_turn(
            board=self.board,
            hooks=self.hooks,
            settings=self.settings,
            budget=self.budget,
            turn=turn,
            started_at=self.started_at,
        )
        last_action = self._last_action(messages)
        prompt = view.prompt + (f"\n\n上一动作结果：{last_action}" if last_action else "")
        self.actions.bind_turn(turn, view)
        return Context(
            system_prompt=view.system,
            messages=(UserMessage(content=prompt),),
            tools=self.tool_specs,
        )

    @staticmethod
    def _last_action(messages: tuple[Message, ...]) -> str:
        """返回最近一次工具调用的结果文本。"""
        for message in reversed(messages):
            if isinstance(message, ToolResultMessage):
                return message.content[:_LAST_ACTION_LIMIT]
        return ""

    def finish(self) -> Dict[str, Any]:
        """按停止原因收敛黑板：硬停止、已交付或轮次耗尽的终态。"""
        work = self.board.work
        if self.halt is not None:
            if self.halt.force_synthesize and self.board.active_evidence():
                self.board.merge(run_synthesizer(self.state, work))
        elif not self.actions.finished:
            if self.board.active_evidence():
                self.board.merge(run_synthesizer(self.state, work))
            else:
                work.update({
                    "system_status": ResearchStatus.TIMEOUT.value,
                    "stop_reason": StopReason.MAX_TURNS.value,
                    "cancelled": False,
                })
        work["turn_count"] = self.turn
        return work

    def close(self) -> None:
        """收敛剩余子智能体并释放并发执行器。"""
        self.board.close()


def lead_agent_node(state: AutonomousAgentState) -> Dict[str, Any]:
    """Lead Agent Loop：原生 Team 工具调用 → 证据吸收 → 收敛交付。"""
    refusal = refusal_for_disclosure_request(
        str(state.get("user_query") or state.get("keyword") or ""))
    if refusal:
        return _disclosure_refusal_delta(state, refusal)
    loop = _LeadLoop(state)
    try:
        emit_progress(
            loop.hooks,
            f"[agent_start] {agent_display_name('research.orchestrator')}启动选品调研 · "
            f"调研主题：【{loop.keyword}】",
            5,
        )
        with get_model_runtime().agent_client() as session:
            loop.harness.run(
                session=session,
                tools=loop.tools,
                prompt=f"{loop.keyword}\n{loop.query}".strip(),
                system_prompt="",
                max_turns=loop.budget.max_turns,
                turn_context=loop.turn_context,
                before_turn=loop.before_turn,
            )
        return loop.finish()
    finally:
        loop.close()