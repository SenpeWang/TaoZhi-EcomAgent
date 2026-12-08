"""调研 Lead Agent：DSH Agent Teams 风格的模型驱动工具循环。

Lead 负责理解 Mission、创建 Team 任务、派发/等待子智能体、吸收证据并收敛交付；
turn 循环、预算、取消与工具派发统一由 ``Agent`` 框架负责，本模块只提供业务策略：
提示词渲染、结构化决策、Team 动作工具与证据账本。
"""
from __future__ import annotations

import contextvars
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait as wait_futures
from typing import Any, Dict, List, Mapping

from opentelemetry import context as otel_context

from taozhi.application.agent.runtime import Agent, AgentTool, tool_call_turn
from taozhi.domain import telemetry
from taozhi.domain.agent_catalog import agent_display_name
from taozhi.domain.ai.types import AssistantMessage, Tool
from taozhi.domain.disclosure_guard import refusal_for_disclosure_request
from taozhi.domain.research import (
    AgentRunState,
    ResearchBudget,
    ResearchStatus,
    StopReason,
    SubagentTaskSpec,
    authorize_subagent_tasks,
    classify_research_scope,
    classify_steering_impact,
    evaluate_hard_stop,
)
from taozhi.domain.interfaces.mcp import get_mcp_client
from taozhi.domain.research import ToolCaller, tools_for_caller
from taozhi.config import get_settings
from taozhi.domain.context_budget import plan_sections
from taozhi.domain.interfaces.model_runtime import ModelTier, get_model_runtime
from taozhi.application.memory.compression import compact_evidence
from taozhi.application.memory.context import ContextWindow, context_budget, token_profile
from taozhi.application.memory.recall import render_long_term
from taozhi.application.memory.working import WorkingMemory, normalize_working_steps
from .prompts import RESEARCH_PROMPTS

from .hooks import (
    bump_progress,
    collect_new_steering,
    emit_progress,
    emit_working_memory,
    get_hooks,
    is_cancelled,
)
from .orchestration import (
    build_lead_prompt,
    decide_lead_action,
    default_fallback_tasks,
    serialize_task,
)
from .coordinator_tool import coordinator_tool_node
from .quick_answer import quick_answer_worker_node
from .reporter import synthesizer_node
from .schemas import AutonomousAgentState, LeadDecisionSchema, active_evidence
from .subagents import subagent_worker_node
from .task_board import current_task_board

_ACTION_SPECS: Dict[str, str] = {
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


def _merge_subagent_result(state: Dict[str, Any], delta: Dict[str, Any]) -> None:
    """把子智能体/速答节点返回的增量合并进 Lead 黑板。"""
    for key in ("evidence_pool", "audit_trail", "artifacts", "llm_route_history",
                "invalidated_evidence_ids", "steering_inbox", "steering_event_ids"):
        value = delta.get(key)
        if isinstance(value, list):
            state[key].extend(value)
    for key in ("report", "outline", "system_status", "stop_reason", "cancelled",
                "active_llm_endpoint", "decision_reason"):
        if key in delta and delta[key] is not None:
            state[key] = delta[key]


def _run_subagent(state: Dict[str, Any], task: SubagentTaskSpec,
                  cancel_event: threading.Event,
                  steering_messages: List[str],
                  parent_context: Any = None) -> Dict[str, Any]:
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


def _run_synthesizer(state: Dict[str, Any], work: Dict[str, Any]) -> Dict[str, Any]:
    """在研报分析师 AGENT span 内合成报告并返回黑板增量。"""
    with telemetry.node_span("research.synthesizer", "AGENT",
                             {"agent.name": "research.synthesizer"}) as span:
        delta = synthesizer_node({**state, **work,
                                  "hook_run_id": state.get("hook_run_id", "")})
        transition = next(iter(delta.get("audit_trail") or []), None)
        if span is not None and isinstance(transition, dict):
            span.set_attribute("agent_id", str(transition.get("agent_id") or ""))
        return delta


def _run_quick_answer(state: Dict[str, Any], work: Dict[str, Any]) -> Dict[str, Any]:
    """在速答 Worker AGENT span 内完成一次问答并返回黑板增量。"""
    with telemetry.node_span("research.quick_answer_worker", "AGENT",
                             {"agent.name": "research.quick_answer"}):
        return quick_answer_worker_node({**state, **work,
                                         "hook_run_id": state.get("hook_run_id", "")})


def _specs_from_decision(decision: Any, keyword: str, scope: Any, turn: int) -> List[SubagentTaskSpec]:
    """把 Lead 决策中的子任务提案转换为领域子任务规约。"""
    return [SubagentTaskSpec(
        task_id=f"t{turn}_sub{index + 1}_{int(time.time() * 1000) % 100000}",
        role=sub.role, goal=sub.goal,
        suggested_tools=tuple(sub.suggested_tools),
        seed_queries=tuple(sub.seed_queries or [keyword]),
        channel_hint=sub.channel_hint, output_format=sub.output_format,
        source_guidance=sub.source_guidance, boundaries=sub.boundaries,
        expected_evidence=sub.expected_evidence, model_tier=sub.model_tier,
    ) for index, sub in enumerate(decision.subtasks)]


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
    """一次 Lead 运行的业务策略与黑板：Team 动作、证据压缩与收敛交付。"""

    def __init__(self, state: AutonomousAgentState) -> None:
        """从图状态恢复黑板、预算与并发执行器。"""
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
            "active_llm_endpoint": str(state.get("active_llm_endpoint") or ""),
            "llm_route_history": [],
            "decision_reason": str(state.get("decision_reason") or ""),
            "working_memory": dict(state["working_memory"]),
            "long_term_memory": list(state["long_term_memory"]),
            "compactions": list(state["compactions"]),
            "context_stats": dict(state["context_stats"]),
        }
        self.turn = 0
        self.coordinator_calls = int(state.get("coordinator_tool_calls", 0))
        self.guard_rejections: List[str] = []
        self.team_tasks: Dict[str, SubagentTaskSpec] = {}
        self.queued_messages: Dict[str, List[str]] = {}
        self.running: Dict[str, tuple[Future, threading.Event, List[str]]] = {}
        self.board = current_task_board()
        self.settings = get_settings()
        self.profile = token_profile(self.settings)
        self.window_budget = context_budget(self.settings)
        self.working = WorkingMemory.from_dict(self.work["working_memory"])
        self.working.goal = self.query or self.keyword
        self.executor = ThreadPoolExecutor(
            max_workers=self.budget.max_parallel_subagents,
            thread_name_prefix="research-team",
        )
        self.parsed: LeadDecisionSchema | None = None
        self.scope = classify_research_scope(self.query, [])
        self.halt: Any = None
        self.finished = False

    def tools(self) -> tuple[AgentTool, ...]:
        """把 Lead 的 Team 动作登记为 Agent 工具目录。"""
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
            for name, description in _ACTION_SPECS.items()
        )

    def before_turn(self, turn: int) -> str | None:
        """每轮开始前评估交付完成状态、取消与硬停止预算。"""
        self.turn = turn
        if self.finished:
            return "finished"
        cancelled = is_cancelled(self.hooks, bool(self.work.get("cancelled")))
        elapsed = max(0.0, time.time() - self.started_at)
        hard_stop = evaluate_hard_stop(
            turn=turn, elapsed_seconds=elapsed, cancelled=cancelled,
            has_report=bool(self.work.get("report")),
            evidence_count=len(active_evidence(self.work)), budget=self.budget)
        if not hard_stop.should_stop:
            return None
        self.halt = hard_stop
        self.work.update({
            "turn_count": turn,
            "decision_reason": hard_stop.rationale,
            "system_status": hard_stop.system_status,
            "stop_reason": hard_stop.stop_reason.value,
            "cancelled": cancelled,
        })
        return "halted"

    def _summarize_context(self, payload: str) -> str:
        """用快模型压缩上下文摘要；失败返回空串，由调用方回退确定性结果。"""
        system, prompt = RESEARCH_PROMPTS.render(
            "research.context.compact",
            {"max_tokens": int(self.settings.context_summary_max_tokens), "payload": payload},
        )
        try:
            with get_model_runtime().client(
                    on_attempt=self.hooks.model_call_observer("memory.compact")) as llm:
                return llm.chat(
                    prompt or "",
                    tier=ModelTier.FAST,
                    system=system or "",
                    max_tokens=int(self.settings.context_summary_max_tokens),
                ).strip()
        except Exception as exc:
            telemetry.record_diagnostic("context.compact", "fallback", exc)
            return ""

    def _collect_running(self) -> None:
        """收取所有已完成的子智能体结果并更新证据/审计/Team 任务板。"""
        for task_id, (future, _cancel, _messages) in list(self.running.items()):
            if not future.done():
                continue
            try:
                delta = future.result()
            except Exception as exc:
                telemetry.record_diagnostic("workflow.subagent", "failed", exc)
                delta = {}
            _merge_subagent_result(self.work, delta)
            self.running.pop(task_id, None)

    def wait_all(self, timeout: float) -> None:
        """等待全部在跑子智能体结束（最多 timeout 秒）并收取结果。"""
        if not self.running:
            return
        pending = [entry[0] for entry in self.running.values()]
        wait_futures(pending, timeout=max(0.0, timeout))
        self._collect_running()

    def _authorize(self, specs: List[SubagentTaskSpec]) -> List[SubagentTaskSpec]:
        """按领域预算授权子任务，越界时回落白名单起步任务。"""
        history_goals = [str(ev.get("goal") or "") for ev in active_evidence(self.work)]
        plan = authorize_subagent_tasks(
            specs, scope=self.scope, budget=self.budget, history_goals=history_goals)
        authorized = list(plan.tasks)
        self.guard_rejections.extend(plan.guard_rejections)
        if not authorized:
            authorized = list(authorize_subagent_tasks(
                default_fallback_tasks(self.keyword, self.scope, self.work["steering_inbox"]),
                scope=self.scope, budget=self.budget, history_goals=history_goals).tasks)
            self.guard_rejections.append("Lead 提案均超出调研边界，已按白名单重置起步任务")
        if self.board is not None and authorized:
            try:
                self.board.create_tasks(authorized)
            except Exception as exc:
                telemetry.record_diagnostic("storage.write", "failed", exc)
                self.guard_rejections.append("Team 任务板写入失败，本轮停止派发")
                authorized = []
        return authorized

    def _create_team_tasks(self, arguments: Mapping[str, Any]) -> str:
        """在 Team 任务板登记待派发子任务，本轮不派发。"""
        del arguments
        specs = _specs_from_decision(self._require_parsed(), self.keyword, self.scope, self.turn)
        if not specs:
            return "本轮无新增子任务提案"
        authorized = self._authorize(specs)
        if not authorized:
            return "提案未通过领域授权"
        for task in authorized:
            self.team_tasks[task.task_id] = task
        emit_progress(self.hooks, f"[agent_start] Team 任务板新增 {len(authorized)} 项待派发任务")
        return f"已登记 {len(authorized)} 项 Team 任务"

    def _spawn_subagents(self, arguments: Mapping[str, Any]) -> str:
        """授权并并发派发子智能体，本轮阻塞收集结果。"""
        del arguments
        parsed = self._require_parsed()
        specs = _specs_from_decision(parsed, self.keyword, self.scope, self.turn)
        if not specs and parsed.task_id in self.team_tasks:
            specs = [self.team_tasks[parsed.task_id]]
        if not specs:
            specs = default_fallback_tasks(self.keyword, self.scope, self.work["steering_inbox"])
        authorized = self._authorize(specs)
        if not authorized:
            if active_evidence(self.work):
                _merge_subagent_result(self.work, _run_synthesizer(self.state, self.work))
            self.finished = True
            return "无可派发子任务，已收敛当前证据"
        for task in authorized:
            self.team_tasks[task.task_id] = task
        roles = " / ".join(agent_display_name(task.role) for task in authorized)
        bump_progress(
            self.hooks, 10, 25,
            f"[agent_start] 第 {self.turn} 轮派发 {len(authorized)} 项专职分析（{roles}）",
        )
        team_context = otel_context.get_current()
        for task in authorized:
            cancel_event = threading.Event()
            messages: List[str] = list(self.queued_messages.pop(task.task_id, []))
            child_context = contextvars.copy_context()
            future = self.executor.submit(
                child_context.run, _run_subagent, {**self.state, **self.work}, task,
                cancel_event, messages, team_context)
            self.running[task.task_id] = (future, cancel_event, messages)
        self.wait_all(max(1.0, self.budget.timeout_seconds - (time.time() - self.started_at)))
        return f"已派发 {len(authorized)} 项专职分析并收集本轮结果"

    def _wait_subagents(self, arguments: Mapping[str, Any]) -> str:
        """等待在跑子智能体完成并收集证据。"""
        timeout_ms = int(arguments.get("timeout_ms") or 0)
        timeout = (timeout_ms / 1000.0 if timeout_ms
                   else max(1.0, self.budget.timeout_seconds - (time.time() - self.started_at)))
        self.wait_all(timeout)
        return "已收集完成子智能体的证据"

    def _send_message(self, arguments: Mapping[str, Any]) -> str:
        """向在跑或待派发子智能体转发 Lead 补充指令。"""
        del arguments
        parsed = self._require_parsed()
        target = parsed.task_id or parsed.subagent_name
        entry = self.running.get(target)
        if entry is None:
            entry = next((value for task_id, value in self.running.items()
                          if task_id == target or (self.team_tasks.get(task_id)
                          and self.team_tasks[task_id].role == parsed.subagent_name)), None)
        if entry is not None and parsed.message:
            entry[2].append(parsed.message)
            emit_progress(self.hooks, f"[steering] 已向子智能体 {target or parsed.subagent_name} 转达 Lead 消息")
            return "消息已转达在跑子智能体"
        if parsed.message:
            self.queued_messages.setdefault(target, []).append(parsed.message)
            return "消息已排入待派发队列"
        return "无消息可转达"

    def _interrupt_agent(self, arguments: Mapping[str, Any]) -> str:
        """请求中断指定在跑子智能体。"""
        del arguments
        parsed = self._require_parsed()
        target = parsed.task_id or parsed.subagent_name
        entry = self.running.get(target)
        if entry is None:
            return "目标子智能体不在运行中"
        entry[1].set()
        emit_progress(self.hooks, f"[system] 已请求中断子智能体 {target or parsed.subagent_name}")
        return "已请求中断"

    def _call_coordinator_tool(self, arguments: Mapping[str, Any]) -> str:
        """协调员直接调用一次授权 MCP 工具并吸收结果。"""
        del arguments
        parsed = self._require_parsed()
        self.coordinator_calls += 1
        emit_progress(self.hooks, f"[tool_execution_start] [调研协调员] 直接调用工具 {parsed.tool_name}")
        delta = coordinator_tool_node({**self.state, **self.work,
                                       "tool_name": parsed.tool_name.strip(),
                                       "query_or_url": parsed.query_or_url.strip(),
                                       "timezone": parsed.timezone})
        _merge_subagent_result(self.work, delta)
        return f"已调用 {parsed.tool_name.strip()} 并吸收结果"

    def _quick_answer(self, arguments: Mapping[str, Any]) -> str:
        """简单问题直接速答并结束本次调研。"""
        del arguments
        delta = _run_quick_answer(self.state, self.work)
        _merge_subagent_result(self.work, delta)
        self.finished = True
        return "速答已完成"

    def _finalize(self, arguments: Mapping[str, Any]) -> str:
        """等待在跑子智能体后收敛生成研报并结束本次调研。"""
        del arguments
        self.wait_all(max(1.0, self.budget.timeout_seconds - (time.time() - self.started_at)))
        _merge_subagent_result(self.work, _run_synthesizer(self.state, self.work))
        self.finished = True
        return "已收敛生成研报"

    def _replan(self, arguments: Mapping[str, Any]) -> str:
        """本轮无可执行动作，交回下一轮重新决策。"""
        del arguments
        return "本轮无可执行动作，进入下一轮决策"

    def _require_parsed(self) -> LeadDecisionSchema:
        """返回本轮 Lead 决策对象。"""
        if self.parsed is None:
            raise RuntimeError("Lead 决策尚未生成")
        return self.parsed

    def _normalize_action(self, parsed: LeadDecisionSchema) -> str:
        """按剩余预算把不可执行动作改写为收敛或下一轮重决策。"""
        action = parsed.action
        has_evidence = bool(active_evidence(self.work))
        if action == "call_tool":
            exhausted = self.coordinator_calls >= self.budget.max_coordinator_tool_calls
            if exhausted or not parsed.tool_name.strip():
                return "finalize_report" if has_evidence else "replan"
        if action == "quick_answer":
            direct = (self.turn == 1 and not has_evidence
                      and not self.work["steering_inbox"])
            if not direct:
                return "finalize_report" if has_evidence else "replan"
        if action == "finalize_report" and not has_evidence:
            return "replan"
        return action

    def decide(self, turn: int, context: Any) -> AssistantMessage:
        """压缩证据、渲染协调提示词并产出一轮 Team 动作决策。"""
        del context
        self.turn = turn
        delta_texts, delta_ids, all_steering = collect_new_steering(
            {**self.state, "steering_inbox": self.work["steering_inbox"],
             "steering_event_ids": self.work["steering_event_ids"]}, self.hooks)
        if delta_texts:
            self.work["steering_inbox"].extend(delta_texts)
            self.work["steering_event_ids"].extend(delta_ids)
            emit_progress(
                self.hooks,
                f"[steering] 已接收 {len(delta_texts)} 条补充干预指令，正在动态调整调研计划",
            )
        self.scope = classify_research_scope(self.query, all_steering)
        mcp_specs = get_mcp_client().list_tool_specs(
            tools_for_caller(ToolCaller.ORCHESTRATOR, self.scope))
        with telemetry.node_span("research.orchestrator", "AGENT",
                                 {"agent.name": "research.orchestrator"}) as lead_span:
            active_for_prompt = active_evidence(self.work)
            self.working.update_from_turn(
                decision_reason=str(self.work.get("decision_reason") or ""),
                outline=self.work.get("outline") or [],
                steering=self.work["steering_inbox"],
                tasks=[
                    {
                        "task_id": task_id,
                        "status": (
                            ("running" if not self.running[task_id][0].done() else "done")
                            if task_id in self.running else "pending"
                        ),
                        "goal": task.goal,
                    }
                    for task_id, task in self.team_tasks.items()
                ],
                evidence=active_for_prompt,
                open_questions=self.guard_rejections,
            )
            self.work["working_memory"] = self.working.to_dict()
            working_block = self.working.render(
                max_chars=int(self.settings.memory_context_budget_tokens))
            memory_block = render_long_term(
                self.work["long_term_memory"],
                max_chars=int(self.settings.memory_context_budget_tokens),
            )
            compaction = compact_evidence(
                active_for_prompt,
                budget_tokens=int(self.settings.context_evidence_budget_tokens),
                keep_recent=int(self.settings.context_keep_recent_items),
                excerpt_chars=int(self.settings.memory_evidence_excerpt_chars),
                profile=self.profile,
            )
            window = ContextWindow(sections={
                "working": working_block,
                "long_term": memory_block,
                "short_term": "".join(
                    str(item.get("summary") or "") for item in active_for_prompt),
            })
            section_tokens = window.tokens(profile=self.profile)
            if (self.settings.context_compression_enabled
                    and bool(plan_sections(section_tokens, self.window_budget))):
                compaction = compact_evidence(
                    active_for_prompt,
                    budget_tokens=int(self.settings.context_evidence_budget_tokens),
                    keep_recent=int(self.settings.context_keep_recent_items),
                    excerpt_chars=int(self.settings.memory_evidence_excerpt_chars),
                    profile=self.profile,
                    summarizer=self._summarize_context,
                )
            context_note = ""
            if compaction.dropped_ids:
                context_note = (
                    "较早证据压缩摘要（原文以证据编号保存在操作账本，禁止改写其中数字）：\n"
                    + compaction.summary
                )
                self.work["compactions"].append(compaction.to_dict())
                self.work["compactions"] = self.work["compactions"][
                    -int(self.settings.context_compaction_history_limit):
                ]
            self.work["context_stats"] = {
                "turn": turn,
                "evidence_total": len(active_for_prompt),
                "evidence_kept": len(compaction.kept),
                "evidence_tokens_before": compaction.tokens_before,
                "evidence_tokens_after": compaction.tokens_after,
                "dropped": len(compaction.dropped_ids),
                "used_model": compaction.used_model,
                "section_tokens": section_tokens,
            }
            with telemetry.node_span("context.compact", "CHAIN", {
                    "context.tokens_before": compaction.tokens_before,
                    "context.tokens_after": compaction.tokens_after,
                    "context.dropped": len(compaction.dropped_ids),
                    "context.used_model": compaction.used_model,
            }):
                pass
            with telemetry.node_span("context.prepare_coordinator", "CHAIN", {
                    "context.evidence_count": len(active_for_prompt),
                    "context.tool_count": len(mcp_specs),
            }) as prepare_span:
                system, prompt = build_lead_prompt(
                    keyword=self.keyword, query=self.query, newly_arrived=delta_texts,
                    all_inbox=self.work["steering_inbox"], notices=self.guard_rejections,
                    mcp_specs=mcp_specs,
                    remaining_turns=max(0, self.budget.max_turns - turn),
                    remaining_sec=max(0.0, self.budget.timeout_seconds
                                      - (time.time() - self.started_at)),
                    max_parallel_subagents=self.budget.max_parallel_subagents,
                    remaining_coordinator_calls=max(
                        0, self.budget.max_coordinator_tool_calls - self.coordinator_calls),
                    active_ev=compaction.kept,
                    memory_block=memory_block,
                    working_block=working_block,
                    context_note=context_note,
                    evidence_total=len(active_for_prompt),
                )
                team_board_lines = [
                    f"- {task_id}: {agent_display_name(task.role)} | {task.goal[:80]}"
                    for task_id, task in self.team_tasks.items()
                ] or ["（暂无 Team 任务）"]
                subagent_lines = []
                for task_id, (future, _cancel, _messages) in self.running.items():
                    subagent_lines.append(
                        f"- {task_id}: {agent_display_name(self.team_tasks[task_id].role)} | "
                        f"{'running' if not future.done() else 'done'}")
                prompt = (prompt + "\n\nTeam 任务板：\n" + "\n".join(team_board_lines)
                          + "\n\n子智能体目录：\n"
                          + ("\n".join(subagent_lines) or "（暂无在跑子智能体）"))
                if prepare_span is not None:
                    prepare_span.set_attribute("context.output_chars", len(prompt))
            parsed, route_events, last_ep = decide_lead_action(
                state={**self.state, **self.work}, hooks=self.hooks, system=system,
                prompt=prompt, keyword=self.keyword, scope=self.scope,
                all_inbox=self.work["steering_inbox"], outline=self.work["outline"],
                active_ev=active_evidence(self.work))
            if lead_span is not None:
                lead_span.set_attribute(
                    "research.next_action",
                    {"spawn_subagent": "dispatch_subagents",
                     "finalize_report": "synthesizer"}.get(parsed.action, parsed.action),
                )
                if parsed.action in ("spawn_subagent", "team_task_create"):
                    lead_span.set_attribute("research.dispatched_count", len(parsed.subtasks))
        self.work["llm_route_history"].extend(route_events)
        if last_ep:
            self.work["active_llm_endpoint"] = last_ep
        if parsed.outline:
            self.work["outline"] = [str(item) for item in parsed.outline[:4]]
        elif not self.work["outline"]:
            self.work["outline"] = ["市场概况与消费者痛点", "竞品价格带与卖点格局", "选品优化与落地建议"]
        self.work["decision_reason"] = parsed.thought or ""
        if parsed.working_steps:
            normalized, dropped = normalize_working_steps(
                [step.model_dump() for step in parsed.working_steps],
                self.working.steps,
                max_steps=int(self.settings.research_task_max_steps),
                title_chars=int(self.settings.research_task_step_title_chars),
                notes_chars=int(self.settings.research_task_step_notes_chars),
            )
            if normalized != self.working.steps:
                self.working.steps = normalized
                self.work["working_memory"] = self.working.to_dict()
                emit_working_memory(self.hooks, {
                    "goal": self.working.goal,
                    "steps": normalized,
                    "turn": turn,
                    "dropped": dropped,
                })
        self._invalidate_steered_evidence(delta_texts, parsed)
        self.parsed = parsed
        action = self._normalize_action(parsed)
        return tool_call_turn(action, {})

    def _invalidate_steered_evidence(
        self,
        delta_texts: List[str],
        parsed: LeadDecisionSchema,
    ) -> None:
        """按新增干预指令的影响面作废需要重查的既有证据。"""
        invalid_delta = [str(eid) for eid in parsed.invalidate_evidence_ids if eid]
        if delta_texts and not invalid_delta and active_evidence(self.work):
            for instruction in delta_texts:
                impact = classify_steering_impact(instruction)
                for evidence in active_evidence(self.work):
                    channel = evidence.get("channel")
                    if ((impact.invalidate_web and channel == "web")
                            or (impact.invalidate_wholesale and channel == "sourcing")):
                        if evidence["evidence_id"] not in invalid_delta:
                            invalid_delta.append(evidence["evidence_id"])
        if invalid_delta:
            self.work["invalidated_evidence_ids"].extend(invalid_delta)

    def close(self) -> None:
        """收敛剩余子智能体并关闭并发执行器。"""
        self.wait_all(0)
        self.executor.shutdown(wait=False, cancel_futures=True)

    def finish(self) -> Dict[str, Any]:
        """按停止原因收敛黑板：硬停止、已交付或轮次耗尽的终态。"""
        if self.halt is not None:
            if self.halt.force_synthesize and active_evidence(self.work):
                _merge_subagent_result(self.work, _run_synthesizer(self.state, self.work))
        elif not self.finished:
            if active_evidence(self.work):
                _merge_subagent_result(self.work, _run_synthesizer(self.state, self.work))
            else:
                self.work.update({
                    "system_status": ResearchStatus.TIMEOUT.value,
                    "stop_reason": StopReason.MAX_TURNS.value,
                    "cancelled": False,
                })
        self.work["turn_count"] = self.turn
        return self.work


def lead_agent_node(state: AutonomousAgentState) -> Dict[str, Any]:
    """Lead Agent Loop：模型决策 → Team 任务/子智能体工具 → 证据吸收 → 收敛交付。"""
    query = str(state.get("user_query") or state.get("keyword") or "")
    refusal = refusal_for_disclosure_request(query)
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
        agent = Agent(
            tools=loop.tools(),
            responder=loop.decide,
            before_turn=loop.before_turn,
            max_turns=loop.budget.max_turns,
        )
        agent.prompt(f"{loop.keyword}\n{loop.query}".strip())
        return loop.finish()
    finally:
        loop.close()