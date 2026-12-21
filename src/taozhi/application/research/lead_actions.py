"""Lead 的 Team 动作集合：每个动作是一个带 JSON Schema 的原生工具。"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Any

from pydantic import BaseModel, ValidationError

from taozhi.domain import telemetry
from taozhi.domain.agent.contracts import AgentTool
from taozhi.domain.agent_catalog import agent_display_name
from taozhi.domain.ai.types import Tool
from taozhi.domain.interfaces.memory import get_memory_system
from taozhi.domain.research import (
    ResearchBudget,
    ResearchScope,
    SubagentTaskSpec,
    authorize_subagent_tasks,
    classify_steering_impact,
)

from .coordinator_tool import coordinator_tool_node
from .hooks import RuntimeHooks, bump_progress, emit_progress, emit_working_memory
from .lead_board import LeadBoard
from .lead_context import LeadTurn, collect_board_steering
from .orchestration import default_fallback_tasks
from .quick_answer import quick_answer_worker_node
from .reporter import synthesizer_node
from .schemas import (
    CallToolArguments,
    FinalizeReportArguments,
    InterruptAgentArguments,
    LeadToolArguments,
    QuickAnswerArguments,
    SendSubagentMessageArguments,
    SpawnSubagentArguments,
    TeamTaskCreateArguments,
    WaitSubagentsArguments,
)

_ACTION_TOOLS: dict[str, tuple[str, type[BaseModel]]] = {
    "team_task_create": (
        "在 Team 任务板登记待派发的互不重叠子任务（至少 1 项 subtasks）；本轮仅登记不立即执行，后续可用 spawn_subagent 按 task_id 或新 subtasks 派发。",
        TeamTaskCreateArguments,
    ),
    "spawn_subagent": (
        "并发派发一个或多个调研子智能体（受 max_parallel_subagents 预算限制）：默认并发执行本波次并等待收集结果到黑板；"
        "设 background=true 时异步立即返回任务句柄，供继续派发、用 send_subagent_message 干预、用 interrupt_agent 中断或 wait_subagents 回收。"
        "可传 subtasks 派发新任务，或留空 subtasks 并传 task_id 复用任务板已有任务。",
        SpawnSubagentArguments,
    ),
    "wait_subagents": (
        "等待全部或指定 task_ids 的在跑子智能体完成或达到 timeout_ms 超时上限（0 表示剩余预算），并把已完成结果收取到黑板后继续决策。",
        WaitSubagentsArguments,
    ),
    "send_subagent_message": (
        "向在跑或待派发的子智能体转发补充要求（按 task_id 优先匹配，其次按角色编号 subagent_name 匹配；不在运行中则写入待派发队列）。",
        SendSubagentMessageArguments,
    ),
    "interrupt_agent": (
        "向指定在跑子智能体发送取消中断信号（按 task_id 优先匹配，其次按角色编号 subagent_name 匹配）。",
        InterruptAgentArguments,
    ),
    "call_tool": (
        "协调员直接调用一次授权 MCP 工具做轻量核验（如读取当前时间、核验单个 URL 或单次检索），受 max_coordinator_tool_calls 预算限制，不用于广泛多轮检索。",
        CallToolArguments,
    ),
    "quick_answer": (
        "终止工具；仅限首轮、黑板无有效证据且无动态干预时用于简单单一事实/时间/概念问题，转速答 Worker 直接作答，不生成完整研报。",
        QuickAnswerArguments,
    ),
    "finalize_report": (
        "终止工具；仅当黑板已存在至少 1 份有效证据时可用，等待在跑子智能体结束后按 outline（3-4 个章节）合成终审研报并结束调研。",
        FinalizeReportArguments,
    ),
}

_TERMINAL_ACTIONS = ("quick_answer", "finalize_report")

_NEXT_ACTION_LABELS = {
    "spawn_subagent": "dispatch_subagents",
    "team_task_create": "dispatch_subagents",
    "finalize_report": "synthesizer",
    "quick_answer": "quick_answer",
    "call_tool": "call_tool",
    "wait_subagents": "wait_subagents",
    "send_subagent_message": "send_subagent_message",
    "interrupt_agent": "interrupt_agent",
}


def run_synthesizer(state: dict[str, Any], work: dict[str, Any]) -> dict[str, Any]:
    """在研报分析师 AGENT span 内合成报告并返回黑板增量。"""
    with telemetry.node_span(
        "research.synthesizer", "AGENT", {"agent.name": "research.synthesizer"}
    ) as span:
        delta = synthesizer_node({**state, **work, "hook_run_id": state.get("hook_run_id", "")})
        transition = next(iter(delta.get("audit_trail") or []), None)
        if span is not None and isinstance(transition, dict):
            span.set_attribute("agent_id", str(transition.get("agent_id") or ""))
        return delta


def run_quick_answer(state: dict[str, Any], work: dict[str, Any]) -> dict[str, Any]:
    """在速答 Worker AGENT span 内完成一次问答并返回黑板增量。"""
    with telemetry.node_span(
        "research.quick_answer_worker", "AGENT", {"agent.name": "research.quick_answer"}
    ):
        return quick_answer_worker_node(
            {**state, **work, "hook_run_id": state.get("hook_run_id", "")}
        )


def specs_from_decision(
    arguments: SpawnSubagentArguments | TeamTaskCreateArguments,
    keyword: str,
    turn: int,
) -> list[SubagentTaskSpec]:
    """把 Team 工具参数中的子任务提案转换为领域子任务规约。"""
    return [
        SubagentTaskSpec(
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
            context_brief=sub.context_brief,
        )
        for index, sub in enumerate(arguments.subtasks)
    ]


class TeamActions:
    """Lead 的 Team 动作集合：每个动作是一个带独立 JSON Schema 的原生工具。"""

    def __init__(
        self,
        *,
        board: LeadBoard,
        state: dict[str, Any],
        hooks: RuntimeHooks,
        budget: ResearchBudget,
        started_at: float,
        keyword: str,
        settings: Any,
    ) -> None:
        """保存动作执行所需的黑板、预算与运行时回调。"""
        self.board = board
        self.state = state
        self.hooks = hooks
        self.budget = budget
        self.started_at = started_at
        self.keyword = keyword
        self.settings = settings
        self.turn = 0
        self.scope: ResearchScope | None = None
        self.turn_view: LeadTurn | None = None
        self.finished = False

    def tools(self) -> tuple[AgentTool, ...]:
        """把 Team 动作注册为带 JSON Schema 的 Agent 工具目录。"""
        return tuple(
            AgentTool(
                spec=Tool(
                    name=name,
                    description=description,
                    parameters=model.model_json_schema(),
                ),
                execute=self._wrap(name, model),
                terminal=name in _TERMINAL_ACTIONS,
            )
            for name, (description, model) in _ACTION_TOOLS.items()
        )

    def _validate_preconditions(self, action: str, parsed: Any) -> None:
        """在修改黑板公共状态前提前校验动作前置条件，避免报错回合污染状态。"""
        if action == "team_task_create" and not parsed.subtasks:
            raise ValueError("team_task_create 需要至少一个 subtasks 提案")
        if action == "spawn_subagent" and not parsed.subtasks and parsed.task_id:
            if parsed.task_id not in self.board.team_tasks:
                raise ValueError(f"任务板中不存在 task_id={parsed.task_id}")
        elif action == "call_tool":
            if self.board.coordinator_calls >= self.budget.max_coordinator_tool_calls:
                raise ValueError("协调员直接工具调用预算已用尽，请改派子智能体或收敛交付。")
            if not parsed.tool_name.strip():
                raise ValueError("call_tool 缺少 tool_name，请指定一个授权 MCP 工具。")
        elif action == "quick_answer":
            direct = (
                self.turn == 1
                and not self.board.active_evidence()
                and not self.board.work["steering_inbox"]
            )
            if not direct:
                raise ValueError(
                    "当前不满足速答条件（仅首轮、无证据、无干预时可用），请改派子智能体或收敛交付。"
                )
        elif action == "finalize_report":
            if not self.board.running and not self.board.active_evidence():
                raise ValueError("当前黑板尚无有效证据，不能收敛研报；请先派发子智能体收集证据。")

    def _wrap(self, action: str, model: type[BaseModel]) -> Callable[[Mapping[str, Any]], str]:
        """生成参数校验 + 决策落库 + 审计 span 的执行闭包。"""

        def execute(arguments: Mapping[str, Any]) -> str:
            """校验参数与前置条件、记录决策字段并执行对应 Team 动作。"""
            try:
                parsed = model.model_validate(dict(arguments))
            except ValidationError as exc:
                raise ValueError(f"{action} 参数不合法：{exc.errors()[0].get('msg', '')}") from exc
            self._validate_preconditions(action, parsed)
            self._apply_common(parsed)
            handlers: dict[str, Callable[[Any], str]] = {
                "team_task_create": self._create_team_tasks,
                "spawn_subagent": self._spawn_subagents,
                "wait_subagents": self._wait_subagents,
                "send_subagent_message": self._send_message,
                "interrupt_agent": self._interrupt_agent,
                "call_tool": self._call_coordinator_tool,
                "quick_answer": self._quick_answer,
                "finalize_report": self._finalize,
            }
            with telemetry.node_span(
                "research.orchestrator", "AGENT", {"agent.name": "research.orchestrator"}
            ) as span:
                if span is not None:
                    span.set_attribute(
                        "research.next_action", _NEXT_ACTION_LABELS.get(action, action)
                    )
                    dispatched = len(getattr(parsed, "subtasks", []) or [])
                    if dispatched:
                        span.set_attribute("research.dispatched_count", dispatched)
                return handlers[action](parsed)

        return execute

    def bind_turn(self, turn: int, view: LeadTurn) -> None:
        """绑定本轮轮次与上下文快照，供公共决策字段落库。"""
        self.turn = turn
        self.scope = view.scope
        self.turn_view = view

    def _require_scope(self) -> ResearchScope:
        """返回本轮调研边界。"""
        if self.scope is None:
            raise RuntimeError("Lead 本轮边界尚未初始化")
        return self.scope

    def _require_turn(self) -> LeadTurn:
        """返回本轮决策上下文快照。"""
        if self.turn_view is None:
            raise RuntimeError("Lead 本轮上下文尚未准备")
        return self.turn_view

    def _apply_common(self, arguments: LeadToolArguments) -> None:
        """把工具参数中的大纲、理由、工作步骤与证据失效落回黑板。"""
        work = self.board.work
        work["decision_reason"] = arguments.reason
        if arguments.outline:
            work["outline"] = [str(item) for item in arguments.outline[:4]]
        elif not work["outline"]:
            work["outline"] = [
                "市场概况与消费者痛点",
                "竞品价格带与卖点格局",
                "选品优化与落地建议",
            ]
        if arguments.working_steps:
            turn_view = self._require_turn()
            normalized, dropped = get_memory_system().normalize_working_steps(
                [step.model_dump() for step in arguments.working_steps],
                turn_view.working.steps,
                max_steps=int(self.settings.research_task_max_steps),
                title_chars=int(self.settings.research_task_step_title_chars),
                notes_chars=int(self.settings.research_task_step_notes_chars),
            )
            if normalized != turn_view.working.steps:
                turn_view.working.steps = normalized
                work["working_memory"] = turn_view.working.to_dict()
                emit_working_memory(
                    self.hooks,
                    {
                        "goal": turn_view.working.goal,
                        "steps": normalized,
                        "turn": self.turn,
                        "dropped": dropped,
                    },
                )
        invalid_delta = [str(eid) for eid in arguments.invalidate_evidence_ids if eid]
        if not invalid_delta and self._require_turn().delta_texts and self.board.active_evidence():
            for instruction in self._require_turn().delta_texts:
                impact = classify_steering_impact(instruction)
                for evidence in self.board.active_evidence():
                    channel = evidence.get("channel")
                    if (impact.invalidate_web and channel == "web") or (
                        impact.invalidate_wholesale and channel == "sourcing"
                    ):
                        if evidence["evidence_id"] not in invalid_delta:
                            invalid_delta.append(evidence["evidence_id"])
        if invalid_delta:
            work["invalidated_evidence_ids"].extend(invalid_delta)

    def _authorize(
        self,
        specs: list[SubagentTaskSpec],
        *,
        create_on_board: bool = True,
    ) -> list[SubagentTaskSpec]:
        """按领域预算授权子任务；仅新任务写入持久任务板。"""
        history_goals = [str(ev.get("goal") or "") for ev in self.board.active_evidence()]
        plan = authorize_subagent_tasks(
            specs,
            scope=self._require_scope(),
            budget=self.budget,
            history_goals=history_goals,
            active_running=len(self.board.running),
        )
        authorized = list(plan.tasks)
        self.board.guard_rejections.extend(plan.guard_rejections)
        if not authorized and create_on_board:
            authorized = list(
                authorize_subagent_tasks(
                    default_fallback_tasks(
                        self.keyword, self._require_scope(), self.board.work["steering_inbox"]
                    ),
                    scope=self._require_scope(),
                    budget=self.budget,
                    history_goals=history_goals,
                    active_running=len(self.board.running),
                ).tasks
            )
            self.board.guard_rejections.append("Lead 提案均超出调研边界，已按白名单重置起步任务")
        if create_on_board and self.board.task_board is not None and authorized:
            try:
                self.board.task_board.create_tasks(authorized)
            except Exception as exc:
                telemetry.record_diagnostic("storage.write", "failed", exc)
                self.board.guard_rejections.append("Team 任务板写入失败，本轮停止派发")
                authorized = []
        return authorized

    def _register(self, tasks: list[SubagentTaskSpec]) -> None:
        """把授权任务登记到黑板。"""
        for task in tasks:
            self.board.team_tasks[task.task_id] = task

    def _create_team_tasks(self, arguments: TeamTaskCreateArguments) -> str:
        """在 Team 任务板登记待派发子任务，本轮不派发。"""
        if not arguments.subtasks:
            raise ValueError("team_task_create 需要至少一个 subtasks 提案")
        authorized = self._authorize(specs_from_decision(arguments, self.keyword, self.turn))
        if not authorized:
            return "提案未通过领域授权"
        self._register(authorized)
        ids = ", ".join(task.task_id for task in authorized)
        emit_progress(self.hooks, f"[agent_start] Team 任务板新增 {len(authorized)} 项待派发任务")
        return f"已登记 {len(authorized)} 项 Team 任务（task_ids: {ids}）"

    def _spawn_subagents(self, arguments: SpawnSubagentArguments) -> str:
        """授权并并发派发子智能体；默认收集本波次结果，background=True 时异步返回句柄。"""
        if arguments.subtasks:
            specs = specs_from_decision(arguments, self.keyword, self.turn)
            authorized = self._authorize(specs, create_on_board=True)
        elif arguments.task_id:
            if arguments.task_id not in self.board.team_tasks:
                raise ValueError(f"任务板中不存在 task_id={arguments.task_id}")
            if arguments.task_id in self.board.running:
                return f"子智能体 {arguments.task_id} 已在后台运行中"
            authorized = self._authorize(
                [self.board.team_tasks[arguments.task_id]],
                create_on_board=False,
            )
        else:
            specs = default_fallback_tasks(
                self.keyword, self._require_scope(), self.board.work["steering_inbox"]
            )
            authorized = self._authorize(specs, create_on_board=True)

        if not authorized:
            if self.board.active_evidence() or self.board.running:
                return "本轮提案均与已有证据重叠或未通过授权，请等待在跑任务或调整目标"
            self.finished = True
            return "无可派发子任务，已收敛当前状态"
        self._register(authorized)
        roles = " / ".join(agent_display_name(task.role) for task in authorized)
        handles = ", ".join(f"{task.task_id}({task.role})" for task in authorized)
        bump_progress(
            self.hooks,
            10,
            25,
            f"[agent_start] 第 {self.turn} 轮派发 {len(authorized)} 项专职分析（{roles}）",
        )
        self.board.dispatch(authorized)
        if arguments.background:
            return (
                f"已异步派发 {len(authorized)} 项专职分析（{handles}），子智能体正在后台并发执行；"
                "可继续调用 send_subagent_message / interrupt_agent / wait_subagents 或 finalize_report。"
            )
        completed, still_running = self.board.wait(
            self.board.remaining_seconds(),
            task_ids=[task.task_id for task in authorized],
        )
        if still_running:
            return (
                f"已派发 {len(authorized)} 项专职分析（{handles}）并收回 {len(completed)} 项结果，"
                f"仍有 {len(still_running)} 项在跑（{', '.join(still_running)}）"
            )
        return f"已派发 {len(authorized)} 项专职分析（{handles}）并收集本波次结果（{', '.join(completed) or '已完成'}）"

    def _wait_subagents(self, arguments: WaitSubagentsArguments) -> str:
        """等待全部或指定在跑子智能体完成并收集证据。"""
        if not self.board.running:
            self.board.collect()
            return "当前无在跑子智能体，黑板证据已处于最新状态"
        timeout = (
            arguments.timeout_ms / 1000.0
            if arguments.timeout_ms
            else self.board.remaining_seconds()
        )
        completed, still_running = self.board.wait(timeout, task_ids=arguments.task_ids or None)
        if still_running:
            return (
                f"本轮收回 {len(completed)} 项结果（{', '.join(completed) or '无'}），"
                f"仍有 {len(still_running)} 项在跑（{', '.join(still_running)}）"
            )
        return f"已收集全部完成子智能体的证据（{', '.join(completed) or '最新'}）"

    def _find_running(self, task_id: str, subagent_name: str) -> Any:
        """按任务编号优先、其次按子智能体角色编号查找在跑子智能体句柄。"""
        target = task_id or subagent_name
        entry = self.board.running.get(target)
        if entry is not None:
            return entry
        return next(
            (
                item
                for running_id, item in self.board.running.items()
                if running_id == target
                or (
                    subagent_name
                    and self.board.team_tasks.get(running_id) is not None
                    and self.board.team_tasks[running_id].role == subagent_name
                )
            ),
            None,
        )

    def _send_message(self, arguments: SendSubagentMessageArguments) -> str:
        """向在跑或待派发子智能体转发 Lead 补充指令。"""
        target = arguments.task_id or arguments.subagent_name
        entry = self._find_running(arguments.task_id, arguments.subagent_name)
        if entry is not None and arguments.message:
            lock = getattr(entry, "lock", None)
            if lock is not None:
                with lock:
                    entry.messages.append(arguments.message)
            else:
                entry.messages.append(arguments.message)
            emit_progress(
                self.hooks,
                f"[steering] 已向子智能体 {target or arguments.subagent_name} 转达 Lead 消息",
            )
            return "消息已转达在跑子智能体"
        if arguments.message:
            self.board.queued_messages.setdefault(target, []).append(arguments.message)
            return "消息已排入待派发队列"
        return "无消息可转达"

    def _interrupt_agent(self, arguments: InterruptAgentArguments) -> str:
        """请求中断指定在跑子智能体。"""
        target = arguments.task_id or arguments.subagent_name
        entry = self._find_running(arguments.task_id, arguments.subagent_name)
        if entry is None:
            return "目标子智能体不在运行中"
        entry.cancel_event.set()
        emit_progress(
            self.hooks, f"[system] 已请求中断子智能体 {target or arguments.subagent_name}"
        )
        return "已请求中断"

    def _call_coordinator_tool(self, arguments: CallToolArguments) -> str:
        """协调员直接调用一次授权 MCP 工具并吸收结果。"""
        if self.board.coordinator_calls >= self.budget.max_coordinator_tool_calls:
            raise ValueError("协调员直接工具调用预算已用尽，请改派子智能体或收敛交付。")
        if not arguments.tool_name.strip():
            raise ValueError("call_tool 缺少 tool_name，请指定一个授权 MCP 工具。")
        previous_calls = self.board.coordinator_calls
        self.board.coordinator_calls += 1
        self.board.work["coordinator_tool_calls"] = self.board.coordinator_calls
        delta = coordinator_tool_node(
            {
                **self.state,
                **self.board.work,
                "coordinator_tool_calls": previous_calls,
                "tool_name": arguments.tool_name.strip(),
                "query_or_url": arguments.query_or_url.strip(),
                "timezone": arguments.timezone,
                "tool_args": dict(arguments.tool_args),
            }
        )
        self.board.merge(delta)
        return f"已调用 {arguments.tool_name.strip()} 并吸收结果"

    def _quick_answer(self, arguments: QuickAnswerArguments) -> str:
        """简单问题直接速答并结束本次调研。"""
        del arguments
        direct = (
            self.turn == 1
            and not self.board.active_evidence()
            and not self.board.work["steering_inbox"]
        )
        if not direct:
            raise ValueError(
                "当前不满足速答条件（仅首轮、无证据、无干预时可用），请改派子智能体或收敛交付。"
            )
        self.board.merge(run_quick_answer(self.state, self.board.work))
        self.finished = True
        return "速答已完成"

    def _finalize(self, arguments: FinalizeReportArguments) -> str:
        """等待在跑子智能体并检查新到干预后收敛生成研报，若发现未处理干预则先暂缓收敛。"""
        del arguments
        if self.board.running:
            self.board.wait(self.board.remaining_seconds())
        else:
            self.board.collect()
        delta_texts, _ = collect_board_steering(self.board, self.hooks)
        if delta_texts and self.turn < self.budget.max_turns:
            return (
                "已吸收新到的运行期补充干预指令，暂缓收敛；"
                "请结合补充要求决定是否补充检索，或再次调用 finalize_report 将补充要求纳入最终研报。"
            )
        if not self.board.active_evidence():
            raise ValueError("当前黑板尚无有效证据，不能收敛研报；请先派发子智能体收集证据。")
        self.board.merge(run_synthesizer(self.state, self.board.work))
        self.finished = True
        return "已收敛生成研报"


__all__ = ["TeamActions", "run_quick_answer", "run_synthesizer", "specs_from_decision"]
