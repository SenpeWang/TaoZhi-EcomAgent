"""Lead 每轮决策的上下文准备：干预收集、证据压缩、工作记忆与提示词渲染。"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from taozhi.application.memory.compression import compact_evidence
from taozhi.application.memory.context import ContextWindow, context_budget, token_profile
from taozhi.application.memory.recall import render_long_term
from taozhi.application.memory.working import WorkingMemory
from taozhi.domain import telemetry
from taozhi.domain.agent_catalog import agent_display_name
from taozhi.domain.context_budget import plan_sections
from taozhi.domain.interfaces.mcp import get_mcp_client
from taozhi.domain.interfaces.model_runtime import ModelTier, get_model_runtime
from taozhi.domain.research import (
    ResearchBudget,
    ResearchScope,
    ToolCaller,
    classify_research_scope,
    tools_for_caller,
)

from .hooks import RuntimeHooks, collect_new_steering, emit_progress
from .lead_board import LeadBoard
from .orchestration import build_lead_prompt
from .prompts import RESEARCH_PROMPTS


@dataclass(frozen=True)
class LeadTurn:
    """一轮 Lead 决策所需的上下文快照。"""

    system: str
    prompt: str
    scope: ResearchScope
    working: WorkingMemory
    delta_texts: list[str]


def summarize_context(hooks: RuntimeHooks, settings: Any, payload: str) -> str:
    """用快模型压缩上下文摘要；失败返回空串，由调用方回退确定性结果。

    Args:
        hooks: 运行时回调。
        settings: 运行配置。
        payload: 待压缩上下文。

    Returns:
        压缩摘要；不可用时为空串。
    """
    system, prompt = RESEARCH_PROMPTS.render(
        "research.context.compact",
        {"max_tokens": int(settings.context_summary_max_tokens), "payload": payload},
    )
    try:
        with get_model_runtime().client(
            on_attempt=hooks.model_call_observer("memory.compact")
        ) as llm:
            return llm.chat(
                prompt or "",
                tier=ModelTier.FAST,
                system=system or "",
                max_tokens=int(settings.context_summary_max_tokens),
            ).strip()
    except Exception as exc:
        telemetry.record_diagnostic("context.compact", "fallback", exc)
        return ""


def _collect_steering(board: LeadBoard, hooks: RuntimeHooks) -> tuple[list[str], list[str]]:
    """拉取并去重新到干预指令，写回黑板并广播进度。"""
    delta_texts, delta_ids, all_steering = collect_new_steering(
        {
            **board.state,
            "steering_inbox": board.work["steering_inbox"],
            "steering_event_ids": board.work["steering_event_ids"],
        },
        hooks,
    )
    if delta_texts:
        board.work["steering_inbox"].extend(delta_texts)
        board.work["steering_event_ids"].extend(delta_ids)
        emit_progress(
            hooks,
            f"[steering] 已接收 {len(delta_texts)} 条补充干预指令，正在动态调整调研计划",
        )
    return delta_texts, all_steering


def _compact_evidence(
    *,
    active_evidence: list[Any],
    working_block: str,
    memory_block: str,
    settings: Any,
    hooks: RuntimeHooks,
    profile: Any,
) -> tuple[Any, dict[str, int], str]:
    """按上下文预算压缩证据，返回压缩结果、分节用量与压缩说明。"""
    compaction = compact_evidence(
        active_evidence,
        budget_tokens=int(settings.context_evidence_budget_tokens),
        keep_recent=int(settings.context_keep_recent_items),
        excerpt_chars=int(settings.memory_evidence_excerpt_chars),
        profile=profile,
    )
    window = ContextWindow(
        sections={
            "working": working_block,
            "long_term": memory_block,
            "short_term": "".join(str(item.get("summary") or "") for item in active_evidence),
        }
    )
    section_tokens = window.tokens(profile=profile)
    if settings.context_compression_enabled and bool(
        plan_sections(section_tokens, context_budget(settings))
    ):
        compaction = compact_evidence(
            active_evidence,
            budget_tokens=int(settings.context_evidence_budget_tokens),
            keep_recent=int(settings.context_keep_recent_items),
            excerpt_chars=int(settings.memory_evidence_excerpt_chars),
            profile=profile,
            summarizer=lambda payload: summarize_context(hooks, settings, payload),
        )
    context_note = ""
    if compaction.dropped_ids:
        context_note = (
            "较早证据压缩摘要（原文以证据编号保存在操作账本，禁止改写其中数字）：\n"
            + compaction.summary
        )
    return compaction, section_tokens, context_note


def _team_board_lines(team_tasks: dict[str, Any]) -> list[str]:
    """渲染 Team 任务板摘要。"""
    lines = [
        f"- {task_id}: {agent_display_name(task.role)} | {task.goal[:80]}"
        for task_id, task in team_tasks.items()
    ]
    return lines or ["（暂无 Team 任务）"]


def _subagent_lines(running: dict[str, Any], team_tasks: dict[str, Any]) -> list[str]:
    """渲染在跑子智能体摘要。"""
    lines = []
    for task_id, item in running.items():
        lines.append(
            f"- {task_id}: {agent_display_name(team_tasks[task_id].role)} | "
            f"{'running' if not item.future.done() else 'done'}"
        )
    return lines or ["（暂无在跑子智能体）"]


def prepare_lead_turn(
    *,
    board: LeadBoard,
    hooks: RuntimeHooks,
    settings: Any,
    budget: ResearchBudget,
    turn: int,
    started_at: float,
) -> LeadTurn:
    """收集干预、压缩证据并渲染本轮协调提示词。

    Args:
        board: Lead 黑板。
        hooks: 运行时回调。
        settings: 运行配置。
        budget: 调研预算。
        turn: 当前轮次（从 1 开始）。
        started_at: 本次运行开始时间戳。

    Returns:
        本轮决策上下文快照。
    """
    state = board.state
    work = board.work
    board.collect()
    query = str(state.get("user_query") or state.get("keyword") or "")
    keyword = str(state.get("keyword") or "")
    delta_texts, all_steering = _collect_steering(board, hooks)
    scope = classify_research_scope(query, all_steering)
    mcp_specs = get_mcp_client().list_tool_specs(tools_for_caller(ToolCaller.ORCHESTRATOR, scope))

    active = board.active_evidence()
    working = WorkingMemory.from_dict(work["working_memory"])
    working.goal = query or keyword
    working.update_from_turn(
        decision_reason=str(work.get("decision_reason") or ""),
        outline=work.get("outline") or [],
        steering=work["steering_inbox"],
        tasks=[
            {
                "task_id": task_id,
                "status": (
                    ("running" if not board.running[task_id].future.done() else "done")
                    if task_id in board.running
                    else "pending"
                ),
                "goal": task.goal,
            }
            for task_id, task in board.team_tasks.items()
        ],
        evidence=active,
        open_questions=board.guard_rejections,
    )
    work["working_memory"] = working.to_dict()
    profile = token_profile(settings)
    max_memory_chars = int(settings.memory_context_budget_tokens / max(profile.cjk_weight, 0.01))
    working_block = working.render(max_chars=max_memory_chars)
    memory_block = render_long_term(
        work["long_term_memory"],
        max_chars=max_memory_chars,
    )
    compaction, section_tokens, context_note = _compact_evidence(
        active_evidence=active,
        working_block=working_block,
        memory_block=memory_block,
        settings=settings,
        hooks=hooks,
        profile=profile,
    )
    if compaction.dropped_ids:
        work["compactions"].append(compaction.to_dict())
        work["compactions"] = work["compactions"][-int(settings.context_compaction_history_limit) :]
    work["context_stats"] = {
        "turn": turn,
        "evidence_total": len(active),
        "evidence_kept": len(compaction.kept),
        "evidence_tokens_before": compaction.tokens_before,
        "evidence_tokens_after": compaction.tokens_after,
        "dropped": len(compaction.dropped_ids),
        "used_model": compaction.used_model,
        "section_tokens": section_tokens,
    }
    with telemetry.node_span(
        "context.compact",
        "CHAIN",
        {
            "context.tokens_before": compaction.tokens_before,
            "context.tokens_after": compaction.tokens_after,
            "context.dropped": len(compaction.dropped_ids),
            "context.used_model": compaction.used_model,
        },
    ):
        pass
    with telemetry.node_span(
        "context.prepare_coordinator",
        "CHAIN",
        {
            "context.evidence_count": len(active),
            "context.tool_count": len(mcp_specs),
        },
    ) as prepare_span:
        system, prompt = build_lead_prompt(
            keyword=keyword,
            query=query,
            newly_arrived=delta_texts,
            all_inbox=work["steering_inbox"],
            notices=board.guard_rejections,
            mcp_specs=mcp_specs,
            remaining_turns=max(0, budget.max_turns - turn),
            remaining_sec=max(0.0, budget.timeout_seconds - (time.time() - started_at)),
            max_parallel_subagents=budget.max_parallel_subagents,
            remaining_coordinator_calls=max(
                0, budget.max_coordinator_tool_calls - board.coordinator_calls
            ),
            active_ev=compaction.kept,
            memory_block=memory_block,
            working_block=working_block,
            context_note=context_note,
            evidence_total=len(active),
        )
        prompt = (
            prompt
            + "\n\nTeam 任务板：\n"
            + "\n".join(_team_board_lines(board.team_tasks))
            + "\n\n子智能体目录：\n"
            + "\n".join(_subagent_lines(board.running, board.team_tasks))
        )
        peer_digest = board.bus.peer_digest() if getattr(board, "bus", None) is not None else ""
        if peer_digest:
            prompt += "\n\n协作者近况与消息总线摘要：\n" + peer_digest
        if prepare_span is not None:
            prepare_span.set_attribute("context.output_chars", len(prompt))
    return LeadTurn(
        system=system,
        prompt=prompt,
        scope=scope,
        working=working,
        delta_texts=delta_texts,
    )


__all__ = ["LeadTurn", "prepare_lead_turn", "summarize_context"]
