"""调研 Lead Agent：DSH Agent Teams 风格的模型驱动工具循环。

Lead 负责理解 Mission、创建 Team 任务、派发/等待子智能体、吸收证据并收敛交付；
子智能体复用现有受控 ReAct Worker。本模块是调研编排的唯一入口，替代旧固定
planner 扇出。
"""
from __future__ import annotations

import contextvars
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait as wait_futures
from typing import Any, Dict, List

from opentelemetry import context as otel_context

from taozhi.domain import telemetry
from taozhi.domain.agent_catalog import agent_display_name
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
from .schemas import AutonomousAgentState, active_evidence
from .subagents import subagent_worker_node
from .task_board import current_task_board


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


def lead_agent_node(state: AutonomousAgentState) -> Dict[str, Any]:
    """Lead Agent Loop：模型决策 → Team 任务/子智能体工具 → 证据吸收 → 收敛交付。"""
    hooks = get_hooks(state.get("hook_run_id", ""))
    keyword = str(state.get("keyword") or "")
    query = str(state.get("user_query") or keyword)
    refusal = refusal_for_disclosure_request(query)
    if refusal:
        return _disclosure_refusal_delta(state, refusal)
    started_at = float(state.get("started_at") or time.time())
    budget = ResearchBudget(
        max_turns=int(state.get("max_turns", 5)),
        max_parallel_subagents=int(state.get("max_parallel_subagents", 4)),
        max_subagent_steps=int(state.get("max_subagent_steps", 3)),
        max_coordinator_tool_calls=int(state.get("max_coordinator_tool_calls", 2)),
        timeout_seconds=float(state.get("timeout_seconds", 180.0)),
    )
    work: Dict[str, Any] = {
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
    turn = int(state.get("turn_count", 0))
    coordinator_calls = int(state.get("coordinator_tool_calls", 0))
    guard_rejections: List[str] = []
    team_tasks: Dict[str, SubagentTaskSpec] = {}
    queued_messages: Dict[str, List[str]] = {}
    running: Dict[str, tuple[Future, threading.Event, List[str]]] = {}
    board = current_task_board()
    settings = get_settings()
    profile = token_profile(settings)
    window_budget = context_budget(settings)
    working = WorkingMemory.from_dict(work["working_memory"])
    working.goal = query or keyword

    def summarize_context(payload: str) -> str:
        """用快模型压缩上下文摘要；失败返回空串，由调用方回退确定性结果。"""
        system, prompt = RESEARCH_PROMPTS.render(
            "research.context.compact",
            {"max_tokens": int(settings.context_summary_max_tokens), "payload": payload},
        )
        try:
            with get_model_runtime().client(
                    on_attempt=hooks.model_call_observer("memory.compact")) as llm:
                return llm.chat(
                    prompt or "",
                    tier=ModelTier.FAST,
                    system=system or "",
                    max_tokens=int(settings.context_summary_max_tokens),
                ).strip()
        except Exception as exc:
            telemetry.record_diagnostic("context.compact", "fallback", exc)
            return ""

    executor = ThreadPoolExecutor(max_workers=budget.max_parallel_subagents,
                                  thread_name_prefix="research-team")

    def collect_running() -> None:
        """收取所有已完成的子智能体结果并更新证据/审计/Team 任务板。"""
        for task_id, (future, _cancel, _messages) in list(running.items()):
            if not future.done():
                continue
            try:
                delta = future.result()
            except Exception as exc:
                telemetry.record_diagnostic("workflow.subagent", "failed", exc)
                delta = {}
            _merge_subagent_result(work, delta)
            running.pop(task_id, None)

    def wait_all(timeout: float) -> None:
        """等待全部在跑子智能体结束（最多 timeout 秒）并收取结果。"""
        if not running:
            return
        pending = [entry[0] for entry in running.values()]
        wait_futures(pending, timeout=max(0.0, timeout))
        collect_running()

    emit_progress(hooks, f"[agent_start] {agent_display_name('research.orchestrator')}启动选品调研 · 调研主题：【{keyword}】", 5)
    try:
        while turn < budget.max_turns:
            turn += 1
            cancelled = is_cancelled(hooks, bool(work.get("cancelled")))
            elapsed = max(0.0, time.time() - started_at)
            hard_stop = evaluate_hard_stop(
                turn=turn, elapsed_seconds=elapsed, cancelled=cancelled,
                has_report=bool(work.get("report")),
                evidence_count=len(active_evidence(work)), budget=budget)
            if hard_stop.should_stop:
                work.update({
                    "turn_count": turn, "decision_reason": hard_stop.rationale,
                    "system_status": hard_stop.system_status,
                    "stop_reason": hard_stop.stop_reason.value,
                    "cancelled": cancelled, "outline": work["outline"],
                })
                if hard_stop.force_synthesize and active_evidence(work):
                    _merge_subagent_result(work, _run_synthesizer(state, work))
                return work

            delta_texts, delta_ids, all_steering = collect_new_steering(
                {**state, "steering_inbox": work["steering_inbox"],
                 "steering_event_ids": work["steering_event_ids"]}, hooks)
            if delta_texts:
                work["steering_inbox"].extend(delta_texts)
                work["steering_event_ids"].extend(delta_ids)
                emit_progress(hooks, f"[steering] 已接收 {len(delta_texts)} 条补充干预指令，正在动态调整调研计划")
            scope = classify_research_scope(query, all_steering)
            mcp_specs = get_mcp_client().list_tool_specs(tools_for_caller(ToolCaller.ORCHESTRATOR, scope))
            with telemetry.node_span("research.orchestrator", "AGENT",
                                     {"agent.name": "research.orchestrator"}) as lead_span:
                active_for_prompt = active_evidence(work)
                working.update_from_turn(
                    decision_reason=str(work.get("decision_reason") or ""),
                    outline=work.get("outline") or [],
                    steering=work["steering_inbox"],
                    tasks=[
                        {
                            "task_id": task_id,
                            "status": (
                                ("running" if not running[task_id][0].done() else "done")
                                if task_id in running else "pending"
                            ),
                            "goal": task.goal,
                        }
                        for task_id, task in team_tasks.items()
                    ],
                    evidence=active_for_prompt,
                    open_questions=guard_rejections,
                )
                work["working_memory"] = working.to_dict()
                working_block = working.render(max_chars=int(settings.memory_context_budget_tokens))
                memory_block = render_long_term(
                    work["long_term_memory"],
                    max_chars=int(settings.memory_context_budget_tokens),
                )
                compaction = compact_evidence(
                    active_for_prompt,
                    budget_tokens=int(settings.context_evidence_budget_tokens),
                    keep_recent=int(settings.context_keep_recent_items),
                    excerpt_chars=int(settings.memory_evidence_excerpt_chars),
                    profile=profile,
                )
                window = ContextWindow(sections={
                    "working": working_block,
                    "long_term": memory_block,
                    "short_term": "".join(
                        str(item.get("summary") or "") for item in active_for_prompt),
                })
                section_tokens = window.tokens(profile=profile)
                if (settings.context_compression_enabled
                        and bool(plan_sections(section_tokens, window_budget))):
                    compaction = compact_evidence(
                        active_for_prompt,
                        budget_tokens=int(settings.context_evidence_budget_tokens),
                        keep_recent=int(settings.context_keep_recent_items),
                        excerpt_chars=int(settings.memory_evidence_excerpt_chars),
                        profile=profile,
                        summarizer=summarize_context,
                    )
                context_note = ""
                if compaction.dropped_ids:
                    context_note = (
                        "较早证据压缩摘要（原文以证据编号保存在操作账本，禁止改写其中数字）：\n"
                        + compaction.summary
                    )
                    work["compactions"].append(compaction.to_dict())
                    work["compactions"] = work["compactions"][
                        -int(settings.context_compaction_history_limit):
                    ]
                work["context_stats"] = {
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
                        keyword=keyword, query=query, newly_arrived=delta_texts,
                        all_inbox=work["steering_inbox"], notices=guard_rejections,
                        mcp_specs=mcp_specs,
                        remaining_turns=max(0, budget.max_turns - turn),
                        remaining_sec=max(0.0, budget.timeout_seconds - elapsed),
                        max_parallel_subagents=budget.max_parallel_subagents,
                        remaining_coordinator_calls=max(0, budget.max_coordinator_tool_calls - coordinator_calls),
                        active_ev=compaction.kept,
                        memory_block=memory_block,
                        working_block=working_block,
                        context_note=context_note,
                        evidence_total=len(active_for_prompt),
                    )
                    team_board_lines = [
                        f"- {task_id}: {agent_display_name(task.role)} | {task.goal[:80]}"
                        for task_id, task in team_tasks.items()
                    ] or ["（暂无 Team 任务）"]
                    subagent_lines = []
                    for task_id, (future, _cancel, _messages) in running.items():
                        subagent_lines.append(
                            f"- {task_id}: {agent_display_name(team_tasks[task_id].role)} | "
                            f"{'running' if not future.done() else 'done'}")
                    prompt = (prompt + "\n\nTeam 任务板：\n" + "\n".join(team_board_lines)
                              + "\n\n子智能体目录：\n"
                              + ("\n".join(subagent_lines) or "（暂无在跑子智能体）"))
                    if prepare_span is not None:
                        prepare_span.set_attribute("context.output_chars", len(prompt))
                parsed, route_events, last_ep = decide_lead_action(
                    state={**state, **work}, hooks=hooks, system=system, prompt=prompt,
                    keyword=keyword, scope=scope, all_inbox=work["steering_inbox"],
                    outline=work["outline"], active_ev=active_evidence(work))
                if lead_span is not None:
                    next_action = {
                        "spawn_subagent": "dispatch_subagents",
                        "finalize_report": "synthesizer",
                    }.get(parsed.action, parsed.action)
                    lead_span.set_attribute("research.next_action", next_action)
                    if parsed.action in ("spawn_subagent", "team_task_create"):
                        lead_span.set_attribute("research.dispatched_count", len(parsed.subtasks))
            work["llm_route_history"].extend(route_events)
            if last_ep:
                work["active_llm_endpoint"] = last_ep
            if parsed.outline:
                work["outline"] = [str(item) for item in parsed.outline[:4]]
            elif not work["outline"]:
                work["outline"] = ["市场概况与消费者痛点", "竞品价格带与卖点格局", "选品优化与落地建议"]
            work["decision_reason"] = parsed.thought or ""
            if parsed.working_steps:
                normalized, dropped = normalize_working_steps(
                    [step.model_dump() for step in parsed.working_steps],
                    working.steps,
                    max_steps=int(settings.research_task_max_steps),
                    title_chars=int(settings.research_task_step_title_chars),
                    notes_chars=int(settings.research_task_step_notes_chars),
                )
                if normalized != working.steps:
                    working.steps = normalized
                    work["working_memory"] = working.to_dict()
                    emit_working_memory(hooks, {
                        "goal": working.goal,
                        "steps": normalized,
                        "turn": turn,
                        "dropped": dropped,
                    })

            invalid_delta = [str(eid) for eid in parsed.invalidate_evidence_ids if eid]
            if delta_texts and not invalid_delta and active_evidence(work):
                for instruction in delta_texts:
                    impact = classify_steering_impact(instruction)
                    for ev in active_evidence(work):
                        channel = ev.get("channel")
                        if ((impact.invalidate_web and channel == "web")
                                or (impact.invalidate_wholesale and channel == "sourcing")):
                            if ev["evidence_id"] not in invalid_delta:
                                invalid_delta.append(ev["evidence_id"])
            if invalid_delta:
                work["invalidated_evidence_ids"].extend(invalid_delta)

            if parsed.action in ("spawn_subagent", "team_task_create"):
                if parsed.action == "team_task_create":
                    specs = _specs_from_decision(parsed, keyword, scope, turn)
                elif parsed.action == "spawn_subagent":
                    specs = _specs_from_decision(parsed, keyword, scope, turn)
                    if not specs and parsed.task_id in team_tasks:
                        specs = [team_tasks[parsed.task_id]]
                else:
                    specs = _specs_from_decision(parsed, keyword, scope, turn)
                if not specs:
                    if parsed.action == "team_task_create":
                        continue
                    specs = default_fallback_tasks(keyword, scope, work["steering_inbox"])
                plan = authorize_subagent_tasks(
                    specs, scope=scope, budget=budget,
                    history_goals=[str(ev.get("goal") or "") for ev in active_evidence(work)])
                authorized = list(plan.tasks)
                guard_rejections.extend(plan.guard_rejections)
                if not authorized:
                    authorized = list(authorize_subagent_tasks(
                        default_fallback_tasks(keyword, scope, work["steering_inbox"]),
                        scope=scope, budget=budget,
                        history_goals=[str(ev.get("goal") or "") for ev in active_evidence(work)]).tasks)
                    guard_rejections.append("Lead 提案均超出调研边界，已按白名单重置起步任务")
                if board is not None and authorized:
                    try:
                        board.create_tasks(authorized)
                    except Exception as exc:
                        telemetry.record_diagnostic("storage.write", "failed", exc)
                        guard_rejections.append("Team 任务板写入失败，本轮停止派发")
                        authorized = []
                if not authorized:
                    if parsed.action == "team_task_create":
                        continue
                    if active_evidence(work):
                        _merge_subagent_result(work, _run_synthesizer(state, work))
                    return work
                for task in authorized:
                    team_tasks[task.task_id] = task
                if parsed.action == "team_task_create":
                    emit_progress(hooks, f"[agent_start] Team 任务板新增 {len(authorized)} 项待派发任务")
                    continue
                roles = " / ".join(agent_display_name(task.role) for task in authorized)
                bump_progress(hooks, 10, 25, f"[agent_start] 第 {turn} 轮派发 {len(authorized)} 项专职分析（{roles}）")
                team_context = otel_context.get_current()
                for task in authorized:
                    cancel_event = threading.Event()
                    messages: List[str] = list(queued_messages.pop(task.task_id, []))
                    child_context = contextvars.copy_context()
                    future = executor.submit(
                        child_context.run, _run_subagent, {**state, **work}, task,
                        cancel_event, messages, team_context)
                    running[task.task_id] = (future, cancel_event, messages)
                wait_all(max(1.0, budget.timeout_seconds - (time.time() - started_at)))
                continue

            if parsed.action == "wait_subagents":
                timeout = (parsed.timeout_ms / 1000.0 if parsed.timeout_ms else
                           max(1.0, budget.timeout_seconds - (time.time() - started_at)))
                wait_all(timeout)
                continue

            if parsed.action == "send_subagent_message":
                target = parsed.task_id or parsed.subagent_name
                entry = running.get(target)
                if entry is None:
                    entry = next((value for task_id, value in running.items()
                                  if task_id == target or (team_tasks.get(task_id)
                                  and team_tasks[task_id].role == parsed.subagent_name)), None)
                if entry is not None and parsed.message:
                    entry[2].append(parsed.message)
                    emit_progress(hooks, f"[steering] 已向子智能体 {target or parsed.subagent_name} 转达 Lead 消息")
                elif parsed.message:
                    queued_messages.setdefault(target, []).append(parsed.message)
                continue

            if parsed.action == "interrupt_agent":
                target = parsed.task_id or parsed.subagent_name
                entry = running.get(target)
                if entry is not None:
                    entry[1].set()
                    emit_progress(hooks, f"[system] 已请求中断子智能体 {target or parsed.subagent_name}")
                continue

            if parsed.action == "call_tool":
                if coordinator_calls < budget.max_coordinator_tool_calls and parsed.tool_name.strip():
                    coordinator_calls += 1
                    emit_progress(hooks, f"[tool_execution_start] [调研协调员] 直接调用工具 {parsed.tool_name}")
                    delta = coordinator_tool_node({**state, **work,
                                                   "tool_name": parsed.tool_name.strip(),
                                                   "query_or_url": parsed.query_or_url.strip(),
                                                   "timezone": parsed.timezone})
                    _merge_subagent_result(work, delta)
                    continue
                parsed = parsed.model_copy(update={
                    "action": "finalize_report" if active_evidence(work) else "spawn_subagent"})

            if parsed.action == "quick_answer":
                if turn == 1 and not active_evidence(work) and not work["steering_inbox"]:
                    delta = _run_quick_answer(state, work)
                    _merge_subagent_result(work, delta)
                    work["turn_count"] = turn
                    return work
                parsed = parsed.model_copy(update={
                    "action": "finalize_report" if active_evidence(work) else "spawn_subagent"})

            if parsed.action == "finalize_report" and active_evidence(work):
                wait_all(max(1.0, budget.timeout_seconds - (time.time() - started_at)))
                _merge_subagent_result(work, _run_synthesizer(state, work))
                work["turn_count"] = turn
                return work

        if active_evidence(work):
            _merge_subagent_result(work, _run_synthesizer(state, work))
        else:
            work.update({"system_status": ResearchStatus.TIMEOUT.value,
                         "stop_reason": StopReason.MAX_TURNS.value,
                         "cancelled": False})
        work["turn_count"] = turn
        return work
    finally:
        wait_all(0)
        executor.shutdown(wait=False, cancel_futures=True)