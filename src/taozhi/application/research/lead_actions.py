"""Lead 的 Team 动作集合：每个动作注册为一个可执行的 AgentTool。"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Mapping

from taozhi.domain import telemetry

from taozhi.application.agent.contracts import AgentTool
from taozhi.domain.agent_catalog import agent_display_name
from taozhi.domain.ai.types import Tool
from taozhi.domain.research import (
    ResearchBudget,
    ResearchScope,
    SubagentTaskSpec,
    authorize_subagent_tasks,
)

from .coordinator_tool import coordinator_tool_node
from .hooks import RuntimeHooks, bump_progress, emit_progress
from .lead_board import LeadBoard
from .orchestration import default_fallback_tasks
from .quick_answer import quick_answer_worker_node
from .reporter import synthesizer_node
from .schemas import LeadDecisionSchema

_ACTION_DESCRIPTIONS: Dict[str, str] = {
    "team_task_create": "在 Team 任务板登记待派发的调研子任务",
    "spawn_subagent": "并发派发调研子智能体并在本轮收集结果",
    "wait_subagents": "等待在跑子智能体完成并收集证据",
    "send_subagent_message": "向在跑子智能体转发补充指令",
    "interrupt_agent": "请求中断指定子智能体",
    "call_tool": "协调员直接调用一次授权 MCP 工具",
    "quick_answer": "简单问题直接速答，不生成完整研报",
    "finalize_report": "基于黑板有效证据收敛生成研报",
    "replan": "本轮无可执行动作，交回下一轮重新决策",
}

_TERMINAL_ACTIONS = ("quick_answer", "finalize_report")


def run_synthesizer(state: Dict[str, Any], work: Dict[str, Any]) -> Dict[str, Any]:
    """在研报分析师 AGENT span 内合成报告并返回黑板增量。

    Args:
        state: 图状态。
        work: Lead 黑板。

    Returns:
        报告、工件与审计跃迁增量。
    """
    with telemetry.node_span("research.synthesizer", "AGENT",
                             {"agent.name": "research.synthesizer"}) as span:
        delta = synthesizer_node({**state, **work,
                                  "hook_run_id": state.get("hook_run_id", "")})
        transition = next(iter(delta.get("audit_trail") or []), None)
        if span is not None and isinstance(transition, dict):
            span.set_attribute("agent_id", str(transition.get("agent_id") or ""))
        return delta


def run_quick_answer(state: Dict[str, Any], work: Dict[str, Any]) -> Dict[str, Any]:
    """在速答 Worker AGENT span 内完成一次问答并返回黑板增量。

    Args:
        state: 图状态。
        work: Lead 黑板。

    Returns:
        速答报告、证据与审计增量。
    """
    with telemetry.node_span("research.quick_answer_worker", "AGENT",
                             {"agent.name": "research.quick_answer"}):
        return quick_answer_worker_node({**state, **work,
                                         "hook_run_id": state.get("hook_run_id", "")})


def specs_from_decision(
    decision: LeadDecisionSchema, keyword: str, turn: int
) -> List[SubagentTaskSpec]:
    """把 Lead 决策中的子任务提案转换为领域子任务规约。

    Args:
        decision: 本轮 Lead 决策。
        keyword: 调研关键词。
        turn: 当前轮次。

    Returns:
        领域子任务规约列表。
    """
    return [SubagentTaskSpec(
        task_id=f"t{turn}_sub{index + 1}_{int(time.time() * 1000) % 100000}",
        role=sub.role,
        goal=sub.goal,
        suggested_tools=tuple(sub.suggested_tools),
        seed_queries=tuple(sub.seed_queries or [keyword]),
        channel_hint=sub.channel_hint,
        output_format=sub.output_format,
        source_guidance=sub.source_guidance,
        boundaries=sub.boundaries,
        expected_evidence=sub.expected_evidence,
        model_tier=sub.model_tier,
    ) for index, sub in enumerate(decision.subtasks)]


class TeamActions:
    """Lead 的 Team 动作集合：每个动作是一个可执行的 AgentTool。"""

    def __init__(
        self,
        *,
        board: LeadBoard,
        state: Dict[str, Any],
        hooks: RuntimeHooks,
        budget: ResearchBudget,
        started_at: float,
        keyword: str,
    ) -> None:
        """保存动作执行所需的黑板、预算与运行时回调。"""
        self.board = board
        self.state = state
        self.hooks = hooks
        self.budget = budget
        self.started_at = started_at
        self.keyword = keyword
        self.turn = 0
        self.scope: ResearchScope | None = None
        self.parsed: LeadDecisionSchema | None = None
        self.finished = False

    def tools(self) -> tuple[AgentTool, ...]:
        """把 Team 动作注册为 Agent 工具目录。"""
        handlers = {
            "team_task_create": self._create_team_tasks,
            "spawn_subagent": self._spawn_subagents,
            "wait_subagents": self._wait_subagents,
            "send_subagent_message": self._send_message,
            "interrupt_agent": self._interrupt_agent,
            "call_tool": self._call_coordinator_tool,
            "quick_answer": self._quick_answer,
            "finalize_report": self._finalize,
            "replan": self._replan,
        }
        return tuple(
            AgentTool(
                spec=Tool(name=name, description=description, parameters={"type": "object"}),
                execute=handlers[name],
                terminal=name in _TERMINAL_ACTIONS,
            )
            for name, description in _ACTION_DESCRIPTIONS.items()
        )

    def start_turn(self, turn: int, scope: ResearchScope, parsed: LeadDecisionSchema) -> str:
        """绑定本轮轮次、边界与决策，并返回规范化后的动作名。

        Args:
            turn: 当前轮次。
            scope: 本轮调研边界。
            parsed: 模型结构化决策。

        Returns:
            实际可执行的动作名。
        """
        self.turn = turn
        self.scope = scope
        self.parsed = parsed
        return self._normalize(parsed)

    def _normalize(self, parsed: LeadDecisionSchema) -> str:
        """按剩余预算把不可执行动作改写为收敛或下一轮重决策。"""
        action = parsed.action
        has_evidence = bool(self.board.active_evidence())
        if action == "call_tool":
            exhausted = self.board.coordinator_calls >= self.budget.max_coordinator_tool_calls
            if exhausted or not parsed.tool_name.strip():
                return "finalize_report" if has_evidence else "replan"
        if action == "quick_answer":
            direct = (
                self.turn == 1
                and not has_evidence
                and not self.board.work["steering_inbox"]
            )
            if not direct:
                return "finalize_report" if has_evidence else "replan"
        if action == "finalize_report" and not has_evidence:
            return "replan"
        return action

    def _require_parsed(self) -> LeadDecisionSchema:
        """返回本轮 Lead 决策对象。"""
        if self.parsed is None:
            raise RuntimeError("Lead 决策尚未生成")
        return self.parsed

    def _require_scope(self) -> ResearchScope:
        """返回本轮调研边界。"""
        if self.scope is None:
            raise RuntimeError("Lead 本轮边界尚未初始化")
        return self.scope

    def _authorize(self, specs: List[SubagentTaskSpec]) -> List[SubagentTaskSpec]:
        """按领域预算授权子任务，越界时回落白名单起步任务。"""
        history_goals = [str(ev.get("goal") or "") for ev in self.board.active_evidence()]
        plan = authorize_subagent_tasks(
            specs, scope=self._require_scope(), budget=self.budget, history_goals=history_goals)
        authorized = list(plan.tasks)
        self.board.guard_rejections.extend(plan.guard_rejections)
        if not authorized:
            authorized = list(authorize_subagent_tasks(
                default_fallback_tasks(
                    self.keyword, self._require_scope(), self.board.work["steering_inbox"]),
                scope=self._require_scope(), budget=self.budget,
                history_goals=history_goals).tasks)
            self.board.guard_rejections.append("Lead 提案均超出调研边界，已按白名单重置起步任务")
        if self.board.task_board is not None and authorized:
            try:
                self.board.task_board.create_tasks(authorized)
            except Exception as exc:
                telemetry.record_diagnostic("storage.write", "failed", exc)
                self.board.guard_rejections.append("Team 任务板写入失败，本轮停止派发")
                authorized = []
        return authorized

    def _register(self, tasks: List[SubagentTaskSpec]) -> None:
        """把授权任务登记到黑板。"""
        for task in tasks:
            self.board.team_tasks[task.task_id] = task

    def _create_team_tasks(self, arguments: Mapping[str, Any]) -> str:
        """在 Team 任务板登记待派发子任务，本轮不派发。"""
        del arguments
        specs = specs_from_decision(self._require_parsed(), self.keyword, self.turn)
        if not specs:
            return "本轮无新增子任务提案"
        authorized = self._authorize(specs)
        if not authorized:
            return "提案未通过领域授权"
        self._register(authorized)
        emit_progress(self.hooks, f"[agent_start] Team 任务板新增 {len(authorized)} 项待派发任务")
        return f"已登记 {len(authorized)} 项 Team 任务"

    def _spawn_subagents(self, arguments: Mapping[str, Any]) -> str:
        """授权并并发派发子智能体，本轮阻塞收集结果。"""
        del arguments
        parsed = self._require_parsed()
        specs = specs_from_decision(parsed, self.keyword, self.turn)
        if not specs and parsed.task_id in self.board.team_tasks:
            specs = [self.board.team_tasks[parsed.task_id]]
        if not specs:
            specs = default_fallback_tasks(
                self.keyword, self._require_scope(), self.board.work["steering_inbox"])
        authorized = self._authorize(specs)
        if not authorized:
            if self.board.active_evidence():
                self.board.merge(run_synthesizer(self.state, self.board.work))
            self.finished = True
            return "无可派发子任务，已收敛当前证据"
        self._register(authorized)
        roles = " / ".join(agent_display_name(task.role) for task in authorized)
        bump_progress(
            self.hooks, 10, 25,
            f"[agent_start] 第 {self.turn} 轮派发 {len(authorized)} 项专职分析（{roles}）",
        )
        self.board.dispatch(authorized)
        self.board.wait(self.board.remaining_seconds())
        return f"已派发 {len(authorized)} 项专职分析并收集本轮结果"

    def _wait_subagents(self, arguments: Mapping[str, Any]) -> str:
        """等待在跑子智能体完成并收集证据。"""
        del arguments
        parsed = self._require_parsed()
        timeout = (
            parsed.timeout_ms / 1000.0 if parsed.timeout_ms else self.board.remaining_seconds()
        )
        self.board.wait(timeout)
        return "已收集完成子智能体的证据"

    def _send_message(self, arguments: Mapping[str, Any]) -> str:
        """向在跑或待派发子智能体转发 Lead 补充指令。"""
        del arguments
        parsed = self._require_parsed()
        target = parsed.task_id or parsed.subagent_name
        entry = self.board.running.get(target)
        if entry is None:
            entry = next(
                (item for task_id, item in self.board.running.items()
                 if task_id == target or (
                     self.board.team_tasks.get(task_id)
                     and self.board.team_tasks[task_id].role == parsed.subagent_name)),
                None,
            )
        if entry is not None and parsed.message:
            entry.messages.append(parsed.message)
            emit_progress(
                self.hooks,
                f"[steering] 已向子智能体 {target or parsed.subagent_name} 转达 Lead 消息",
            )
            return "消息已转达在跑子智能体"
        if parsed.message:
            self.board.queued_messages.setdefault(target, []).append(parsed.message)
            return "消息已排入待派发队列"
        return "无消息可转达"

    def _interrupt_agent(self, arguments: Mapping[str, Any]) -> str:
        """请求中断指定在跑子智能体。"""
        del arguments
        parsed = self._require_parsed()
        target = parsed.task_id or parsed.subagent_name
        entry = self.board.running.get(target)
        if entry is None:
            return "目标子智能体不在运行中"
        entry.cancel_event.set()
        emit_progress(
            self.hooks, f"[system] 已请求中断子智能体 {target or parsed.subagent_name}"
        )
        return "已请求中断"

    def _call_coordinator_tool(self, arguments: Mapping[str, Any]) -> str:
        """协调员直接调用一次授权 MCP 工具并吸收结果。"""
        del arguments
        parsed = self._require_parsed()
        self.board.coordinator_calls += 1
        emit_progress(
            self.hooks, f"[tool_execution_start] [调研协调员] 直接调用工具 {parsed.tool_name}"
        )
        delta = coordinator_tool_node({
            **self.state,
            **self.board.work,
            "tool_name": parsed.tool_name.strip(),
            "query_or_url": parsed.query_or_url.strip(),
            "timezone": parsed.timezone,
        })
        self.board.merge(delta)
        return f"已调用 {parsed.tool_name.strip()} 并吸收结果"

    def _quick_answer(self, arguments: Mapping[str, Any]) -> str:
        """简单问题直接速答并结束本次调研。"""
        del arguments
        self.board.merge(run_quick_answer(self.state, self.board.work))
        self.finished = True
        return "速答已完成"

    def _finalize(self, arguments: Mapping[str, Any]) -> str:
        """等待在跑子智能体后收敛生成研报并结束本次调研。"""
        del arguments
        self.board.wait(self.board.remaining_seconds())
        self.board.merge(run_synthesizer(self.state, self.board.work))
        self.finished = True
        return "已收敛生成研报"

    def _replan(self, arguments: Mapping[str, Any]) -> str:
        """本轮无可执行动作，交回下一轮重新决策。"""
        del arguments
        return "本轮无可执行动作，进入下一轮决策"


__all__ = ["TeamActions", "run_quick_answer", "run_synthesizer", "specs_from_decision"]