"""调研 Lead Agent：DSH Agent Teams 风格的模型驱动工具循环。

Lead 负责理解 Mission、创建 Team 任务、派发/等待子智能体、吸收证据并收敛交付。
turn 循环、预算、事件与工具派发统一由 ``AgentHarness`` 负责；本模块只做策略：
本轮上下文准备、结构化决策、决策落库与终态收敛。
"""
from __future__ import annotations

import time
from typing import Any, Dict, List

from taozhi.domain import telemetry

from taozhi.application.agent.contracts import AgentStop, AssistantMessage, tool_call_turn
from taozhi.application.agent.harness import AgentHarness
from taozhi.application.memory.working import normalize_working_steps
from taozhi.config import get_settings
from taozhi.domain.agent_catalog import agent_display_name
from taozhi.domain.disclosure_guard import refusal_for_disclosure_request
from taozhi.domain.research import (
    AgentRunState,
    ResearchBudget,
    ResearchStatus,
    StopReason,
    classify_steering_impact,
    evaluate_hard_stop,
)

from .hooks import emit_progress, emit_working_memory, get_hooks, is_cancelled
from .lead_actions import TeamActions, run_synthesizer
from .lead_board import LeadBoard
from .lead_context import LeadTurn, prepare_lead_turn
from .orchestration import decide_lead_action
from .schemas import AutonomousAgentState, LeadDecisionSchema

_NEXT_ACTION_LABELS = {
    "spawn_subagent": "dispatch_subagents",
    "finalize_report": "synthesizer",
}
_DEFAULT_OUTLINE = ["市场概况与消费者痛点", "竞品价格带与卖点格局", "选品优化与落地建议"]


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
    """一次 Lead 运行的策略：轮前预算、决策落库与终态收敛。"""

    def __init__(self, state: AutonomousAgentState) -> None:
        """从图状态恢复预算、黑板与动作集合。"""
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
        )
        self.harness = AgentHarness()
        self.turn = 0
        self.halt: Any = None

    def before_turn(self, turn: int) -> AgentStop | None:
        """每轮开始前评估交付完成状态、取消与硬停止预算。"""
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

    def decide(self, turn: int, context: Any) -> AssistantMessage:
        """准备本轮上下文、获取结构化决策并落库，产出一个 Team 动作回合。"""
        del context
        with telemetry.node_span("research.orchestrator", "AGENT",
                                 {"agent.name": "research.orchestrator"}) as lead_span:
            turn_ctx = prepare_lead_turn(
                board=self.board,
                hooks=self.hooks,
                settings=self.settings,
                budget=self.budget,
                turn=turn,
                started_at=self.started_at,
            )
            parsed = decide_lead_action(
                state={**self.state, **self.board.work},
                hooks=self.hooks,
                system=turn_ctx.system,
                prompt=turn_ctx.prompt,
                keyword=self.keyword,
                scope=turn_ctx.scope,
                all_inbox=self.board.work["steering_inbox"],
                outline=self.board.work["outline"],
                active_ev=self.board.active_evidence(),
            )
            if lead_span is not None:
                lead_span.set_attribute(
                    "research.next_action",
                    _NEXT_ACTION_LABELS.get(parsed.action, parsed.action),
                )
                if parsed.action in ("spawn_subagent", "team_task_create"):
                    lead_span.set_attribute("research.dispatched_count", len(parsed.subtasks))
        self._apply_decision(parsed, turn_ctx)
        action = self.actions.start_turn(turn, turn_ctx.scope, parsed)
        return tool_call_turn(action, {})

    def _apply_decision(self, parsed: LeadDecisionSchema, turn_ctx: LeadTurn) -> None:
        """把结构化决策中的大纲、理由、工作步骤与证据失效落回黑板。"""
        work = self.board.work
        if parsed.outline:
            work["outline"] = [str(item) for item in parsed.outline[:4]]
        elif not work["outline"]:
            work["outline"] = list(_DEFAULT_OUTLINE)
        work["decision_reason"] = parsed.thought or ""
        if parsed.working_steps:
            normalized, dropped = normalize_working_steps(
                [step.model_dump() for step in parsed.working_steps],
                turn_ctx.working.steps,
                max_steps=int(self.settings.research_task_max_steps),
                title_chars=int(self.settings.research_task_step_title_chars),
                notes_chars=int(self.settings.research_task_step_notes_chars),
            )
            if normalized != turn_ctx.working.steps:
                turn_ctx.working.steps = normalized
                work["working_memory"] = turn_ctx.working.to_dict()
                emit_working_memory(self.hooks, {
                    "goal": turn_ctx.working.goal,
                    "steps": normalized,
                    "turn": self.turn,
                    "dropped": dropped,
                })
        self._invalidate_steered_evidence(parsed, turn_ctx.delta_texts)

    def _invalidate_steered_evidence(
        self, parsed: LeadDecisionSchema, delta_texts: List[str]
    ) -> None:
        """按新增干预指令的影响面作废需要重查的既有证据。"""
        work = self.board.work
        invalid_delta = [str(eid) for eid in parsed.invalidate_evidence_ids if eid]
        if delta_texts and not invalid_delta and self.board.active_evidence():
            for instruction in delta_texts:
                impact = classify_steering_impact(instruction)
                for evidence in self.board.active_evidence():
                    channel = evidence.get("channel")
                    if ((impact.invalidate_web and channel == "web")
                            or (impact.invalidate_wholesale and channel == "sourcing")):
                        if evidence["evidence_id"] not in invalid_delta:
                            invalid_delta.append(evidence["evidence_id"])
        if invalid_delta:
            work["invalidated_evidence_ids"].extend(invalid_delta)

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
    """Lead Agent Loop：模型决策 → Team 任务/子智能体工具 → 证据吸收 → 收敛交付。"""
    refusal = refusal_for_disclosure_request(str(state.get("user_query") or state.get("keyword") or ""))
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
        loop.harness.run(
            tools=loop.actions.tools(),
            responder=loop.decide,
            prompt=f"{loop.keyword}\n{loop.query}".strip(),
            max_turns=loop.budget.max_turns,
            before_turn=loop.before_turn,
        )
        return loop.finish()
    finally:
        loop.close()