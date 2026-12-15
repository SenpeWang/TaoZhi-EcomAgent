"""市场调研自治多智能体 LangGraph 编排图组装与执行入口。"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from contextlib import ExitStack
from typing import Any

from langgraph.graph import END, START, StateGraph

from taozhi.application.memory.recall import recall_long_term
from taozhi.config import get_settings
from taozhi.domain import telemetry
from taozhi.domain.agent_catalog import agent_display_name
from taozhi.domain.interfaces.agent_runtime import AgentSessionPort, get_agent_runtime
from taozhi.domain.interfaces.memory import get_conversation_memory
from taozhi.domain.research import ResearchStatus, StopReason
from taozhi.domain.tool_context import use_tool_principal

from .hooks import (
    RuntimeHooks,
    emit_progress,
    normalize_steering_item,
    register_hooks,
    unregister_hooks,
)
from .lead_agent import lead_agent_node
from .reporter import archive_research
from .schemas import AutonomousAgentState


def _recall_long_term(*, tenant_id: str, keyword: str, memory_recall: bool) -> list[dict]:
    """在执行入口统一召回租户长期记忆；关闭或失败时返回空列表。

    Args:
        tenant_id: 租户标识符。
        keyword: 召回关键词。
        memory_recall: 是否启用长期记忆召回。

    Returns:
        排序后的长期事实列表。
    """
    if not memory_recall:
        return []
    try:
        store = get_conversation_memory().store(tenant_id=tenant_id)
    except Exception as exc:
        telemetry.record_diagnostic("storage.memory", "skipped", exc)
        return []
    settings = get_settings()
    return recall_long_term(
        store=store,
        query=keyword,
        limit=int(settings.memory_long_term_limit),
        min_confidence=float(settings.memory_min_confidence),
        half_life_days=float(settings.memory_recency_half_life_days),
    )


def build_autonomous_agent_graph(
    checkpointer: Any = None, *, require_checkpointer: bool = False
) -> Any:
    """编译真·自治多智能体 Supervisor Loop 状态图。

    Args:
        checkpointer: LangGraph 状态检查点持久化器。
        require_checkpointer: 为 True 时强制断言 ``checkpointer`` 非空。

    Returns:
        编译完成的可执行 LangGraph StateGraph 实例。
    """
    if require_checkpointer and checkpointer is None:
        raise ValueError("启用持久化或中断恢复时必须传入非空 checkpointer（如 PostgresSaver）")
    builder = StateGraph(AutonomousAgentState)
    builder.add_node("lead_agent", lead_agent_node)
    builder.add_node("archive_research", archive_research)

    builder.add_edge(START, "lead_agent")
    builder.add_edge("lead_agent", "archive_research")
    builder.add_edge("archive_research", END)

    return builder.compile(checkpointer=checkpointer)


def _resume_from_prior_checkpoint(
    *,
    graph: Any,
    checkpointer: Any,
    job_id: str,
    run_version: int,
    max_turns: int,
    init_state: AutonomousAgentState,
    seen_init_ids: set[str],
    hooks: RuntimeHooks,
) -> None:
    """若当前为失败/取消后的断点重试执行，逆序从上一版本检查点继承黑板证据与路由轨迹。"""
    if checkpointer is None or not job_id or run_version <= 1:
        return
    for prev_ver in range(run_version - 1, 0, -1):
        try:
            snap = graph.get_state({"configurable": {"thread_id": f"research_{job_id}_{prev_ver}"}})
            vals = (snap.values or {}) if snap else {}
        except Exception as exc:
            telemetry.record_diagnostic("storage.checkpoint", "skipped", exc)
            vals = {}
        if vals and (vals.get("evidence_pool") or vals.get("outline") or vals.get("audit_trail")):
            for list_k in (
                "evidence_pool",
                "invalidated_evidence_ids",
                "outline",
                "audit_trail",
                "artifacts",
            ):
                if vals.get(list_k):
                    init_state[list_k] = list(vals.get(list_k) or [])
            if vals.get("working_memory"):
                init_state["working_memory"] = dict(vals.get("working_memory") or {})
            for txt, eid in zip(
                vals.get("steering_inbox") or [], vals.get("steering_event_ids") or []
            ):
                if eid not in seen_init_ids:
                    seen_init_ids.add(eid)
                    init_state["steering_inbox"].append(txt)
                    init_state["steering_event_ids"].append(eid)
            prior_turn = int(vals.get("turn_count") or 0)
            if prior_turn > 0:
                init_state["turn_count"] = min(prior_turn, max(0, max_turns - 1))
            emit_progress(
                hooks,
                f"[system] [检查点续跑] 已从上一版本检查点恢复 {len(init_state['evidence_pool'])} 份黑板证据，继续推进",
                5,
            )
            break


def _build_research_result_payload(
    *,
    merged_state: dict[str, Any],
    keyword: str,
    conversation_id: str,
    total_elapsed: float,
    session: AgentSessionPort,
    hooks: RuntimeHooks,
) -> dict[str, Any]:
    """聚合并发子智能体证据池与审计轨迹，同时沉淀 AgentSession 长效记忆。"""
    subagents_trace: list[dict[str, Any]] = []
    for tr in merged_state.get("audit_trail", []):
        tool_records = tr.get("tools", [])
        subagents_trace.append(
            {
                "id": tr["agent_id"],
                "role": tr["role"],
                "task_id": tr["task_id"],
                "agent_type": tr["agent_type"],
                "status": tr["state_to"].lower(),
                "decision_reason": tr["decision_reason"],
                "elapsed": tr["elapsed"],
                "tools": [
                    {
                        "name": t["tool_name"],
                        "result_summary": t["result_summary"],
                        "status": t.get("status"),
                        "dispatched": t.get("dispatched"),
                        "data_count": t["data_count"],
                        "parameters": t["parameters"],
                    }
                    for t in tool_records
                ],
                "scratch_files": tr["scratch_files"],
                "summary": tool_records[0]["result_summary"]
                if tool_records
                else tr["decision_reason"],
            }
        )

    invalidated = set(merged_state.get("invalidated_evidence_ids") or [])
    active_ev = [
        ev
        for ev in (merged_state.get("evidence_pool") or [])
        if ev.get("evidence_id") not in invalidated
    ]
    web_items: list[dict[str, Any]] = []
    sourcing_items: list[dict[str, Any]] = []
    web_briefs: list[str] = []
    sourcing_briefs: list[str] = []

    for ev in active_ev:
        p_items = ev.get("platform_items") or {}
        web_items.extend(p_items.get("web") or [])
        sourcing_items.extend(p_items.get("sourcing") or [])
        if ev.get("channel") == "web" and ev.get("summary"):
            web_briefs.append(str(ev["summary"]))
        elif ev.get("channel") == "sourcing" and ev.get("summary"):
            sourcing_briefs.append(str(ev["summary"]))

    platforms_summary = []
    if web_items or web_briefs:
        platforms_summary.append(
            {
                "name": "web",
                "label": "全网网页实时搜索",
                "state": "ok" if web_items else "empty",
                "state_label": "已完成" if web_items else "无匹配条目",
                "items_count": len(web_items),
                "items": web_items[:20],
                "brief": ("；".join(web_briefs))[:180],
            }
        )
    if sourcing_items or sourcing_briefs:
        sourcing_count = len(sourcing_items)
        platforms_summary.append(
            {
                "name": "sourcing",
                "label": "1688与亚马逊货源比价",
                "state": "ok" if sourcing_count > 0 else "empty",
                "state_label": "已完成" if sourcing_count > 0 else "无匹配条目",
                "items_count": sourcing_count,
                "items": sourcing_items[:20],
                "brief": ("；".join(sourcing_briefs))[:180],
            }
        )

    settings = get_settings()
    if merged_state.get("cancelled"):
        emit_progress(hooks, f"[system] 任务已按用户取消请求提前终止 (耗时 {total_elapsed}s)", 100)
    elif (
        merged_state.get("system_status")
        in (
            ResearchStatus.ERROR.value,
            ResearchStatus.TIMEOUT.value,
        )
        and not str(merged_state.get("report") or "").strip()
    ):
        emit_progress(
            hooks,
            f"[system] 协同调研未完成（状态={merged_state.get('system_status')}，耗时 {total_elapsed}s）",
            100,
        )
    else:
        for ev in active_ev:
            if ev.get("channel") != "clock" and ev.get("status") == "ok" and ev.get("summary"):
                session.record_fact(
                    subject=keyword,
                    predicate=agent_display_name(str(ev.get("role") or "调研洞察")),
                    obj=str(ev["summary"])[: int(settings.memory_evidence_excerpt_chars)],
                    source=str(ev.get("evidence_id") or conversation_id or "research"),
                )
        emit_progress(
            hooks, f"[agent_end] 协同调研已完成，终审报告已生成（总耗时 {total_elapsed}s）", 100
        )

    return {
        "report": merged_state.get("report", ""),
        "outline": merged_state.get("outline", []),
        "platforms": platforms_summary,
        "model_calls": hooks.model_calls,
        "elapsed": total_elapsed,
        "artifacts": merged_state.get("artifacts", []),
        "subagents": subagents_trace,
        "audit_trail": merged_state.get("audit_trail", []),
        "evidence_pool": active_ev,
        "working_memory": merged_state.get("working_memory", {}),
        "context_stats": merged_state.get("context_stats", {}),
        "conversation_id": conversation_id,
        "keyword": keyword,
        "system_status": merged_state.get("system_status", ResearchStatus.COMPLETED.value),
        "stop_reason": merged_state.get("stop_reason", StopReason.COMPLETED.value),
        "cancelled": bool(merged_state.get("cancelled", False)),
    }


def execute_autonomous_agents(
    keyword: str,
    user_query: str = "",
    job_id: str = "",
    tenant_id: str = "default",
    run_version: int = 1,
    conversation_id: str = "",
    memory_recall: bool = True,
    checkpointer: Any = None,
    emit_event_fn: Callable[[str, int], None] | None = None,
    initial_steering: list[Any] | None = None,
    timeout_seconds: float = 180.0,
    max_turns: int = 5,
    max_parallel_subagents: int = 4,
    max_subagent_steps: int = 3,
    max_coordinator_tool_calls: int = 2,
    check_cancel_fn: Callable[[], bool] | None = None,
    fetch_steering_fn: Callable[[], list[Any]] | None = None,
    require_checkpointer: bool = False,
    model_call_fn: Callable[[str, dict[str, Any]], None] | None = None,
    result_delta_fn: Callable[[str], None] | None = None,
    result_reset_fn: Callable[[], None] | None = None,
    working_memory_fn: Callable[[dict[str, Any]], None] | None = None,
    mandate_scope: str = "",
    recovery_snapshot: dict[str, Any] | None = None,
    save_recovery_fn: Callable[[dict[str, Any]], None] | None = None,
    principal: Any = None,
) -> dict[str, Any]:
    """在 AgentSession 与检查点保护下启动电商市场自主协同调研系统。

    Args:
        keyword: 目标商品或品类关键词。
        user_query: 用户原始完整提问。
        job_id: 数据库任务主编号（用于组装唯一 LangGraph ``thread_id``）。
        tenant_id: 租户标识符。
        run_version: 当前执行版本号。
        conversation_id: 多轮协同调研会话标识。
        memory_recall: 是否在首轮召回租户长期记忆（评测回放可关闭以保证可复现）。
        checkpointer: LangGraph PostgreSQL 检查点持久化器。
        emit_event_fn: 运行期阶段进度与审计信标推送回调。
        initial_steering: 启动前已入队的用户动态干预列表。
        timeout_seconds: 调研总时间预算上限（秒）。
        max_turns: 主协调器最大决策轮数。
        max_parallel_subagents: 单轮并发子智能体数量上限。
        max_subagent_steps: 单个子智能体最大 ReAct 步数。
        check_cancel_fn: 轮询检查任务是否已取消的回调。
        fetch_steering_fn: 轮询拉取新追加动态干预指令的回调。
        require_checkpointer: 为 True 时未传入持久化 checkpointer 将快速失败。
        model_call_fn: 可选的逐次模型调用计量回调，独立运行时可省略。
        result_delta_fn: 收取报告分析师运行中生成的可见正文。
        result_reset_fn: 撤回未成功的端点尝试已输出的草稿。
        working_memory_fn: 工作记忆快照推送回调，供前端渲染任务步骤树。

    Returns:
        包含终审 Markdown 研报、平台分布、子智能体审计轨迹及路由记录的结果字典。
    """
    if require_checkpointer and checkpointer is None:
        raise ValueError("启用持久化或中断恢复时必须传入非空 checkpointer（如 PostgresSaver）")
    if (result_delta_fn is None) != (result_reset_fn is None):
        raise ValueError("报告正文和草稿重置回调须同时提供")

    hook_run_id = f"run_{uuid.uuid4().hex[:12]}"
    hooks = RuntimeHooks(
        check_cancel_fn=check_cancel_fn,
        fetch_steering_fn=fetch_steering_fn,
        emit_fn=emit_event_fn,
        model_call_fn=model_call_fn,
        result_delta_fn=result_delta_fn,
        result_reset_fn=result_reset_fn,
        working_memory_fn=working_memory_fn,
        save_recovery_fn=save_recovery_fn,
    )
    session = get_agent_runtime().create_session(
        conversation_id=conversation_id or job_id or hook_run_id,
        tenant_id=tenant_id,
    )

    started_at = time.time()
    init_steering_texts: list[str] = []
    init_steering_ids: list[str] = []
    seen_init_ids: set[str] = set()
    for raw_item in initial_steering or []:
        norm = normalize_steering_item(raw_item)
        if norm is not None and norm[0] not in seen_init_ids:
            seen_init_ids.add(norm[0])
            init_steering_ids.append(norm[0])
            init_steering_texts.append(norm[1])

    effective_query = user_query or keyword
    if mandate_scope and mandate_scope not in effective_query:
        effective_query = f"{effective_query}\n[调研范围边界] {mandate_scope}".strip()

    init_state: AutonomousAgentState = {
        "job_id": job_id,
        "tenant_id": tenant_id,
        "run_version": run_version,
        "conversation_id": conversation_id,
        "hook_run_id": hook_run_id,
        "keyword": keyword,
        "user_query": effective_query,
        "steering_inbox": init_steering_texts,
        "steering_event_ids": init_steering_ids,
        "turn_count": 0,
        "max_turns": max_turns,
        "max_parallel_subagents": max_parallel_subagents,
        "max_subagent_steps": max_subagent_steps,
        "max_coordinator_tool_calls": max_coordinator_tool_calls,
        "coordinator_tool_calls": 0,
        "started_at": started_at,
        "timeout_seconds": timeout_seconds,
        "cancelled": False,
        "stop_reason": StopReason.CONTINUE.value,
        "outline": [],
        "evidence_pool": [],
        "invalidated_evidence_ids": [],
        "audit_trail": [],
        "artifacts": [],
        "report": "",
        "long_term_memory": _recall_long_term(
            tenant_id=tenant_id, keyword=keyword, memory_recall=memory_recall
        ),
        "working_memory": {},
        "compactions": [],
        "context_stats": {},
    }
    if recovery_snapshot and isinstance(recovery_snapshot, dict):
        for list_k in (
            "evidence_pool",
            "invalidated_evidence_ids",
            "outline",
            "audit_trail",
            "artifacts",
        ):
            if recovery_snapshot.get(list_k):
                init_state[list_k] = list(recovery_snapshot.get(list_k) or [])
        if recovery_snapshot.get("working_memory"):
            init_state["working_memory"] = dict(recovery_snapshot.get("working_memory") or {})
        prior_turn = int(recovery_snapshot.get("turn_count") or 0)
        if prior_turn > 0:
            init_state["turn_count"] = min(prior_turn, max(0, max_turns - 1))

    graph = build_autonomous_agent_graph(
        checkpointer=checkpointer, require_checkpointer=require_checkpointer
    )
    _resume_from_prior_checkpoint(
        graph=graph,
        checkpointer=checkpointer,
        job_id=job_id,
        run_version=run_version,
        max_turns=max_turns,
        init_state=init_state,
        seen_init_ids=seen_init_ids,
        hooks=hooks,
    )

    thread_id = f"research_{job_id}_{run_version}" if job_id else f"research_{int(time.time())}"
    config = {"configurable": {"thread_id": thread_id}}
    list_fields = (
        "steering_inbox",
        "steering_event_ids",
        "evidence_pool",
        "invalidated_evidence_ids",
        "audit_trail",
        "artifacts",
        "compactions",
    )
    merged_state: dict[str, Any] = dict(init_state)
    for list_key in list_fields:
        merged_state[list_key] = list(init_state[list_key])

    with ExitStack() as scope:
        if principal is not None:
            scope.enter_context(use_tool_principal(principal))
        with telemetry.node_span("worker.research", "CHAIN"):
            register_hooks(hook_run_id, hooks)
            try:
                for chunk in graph.stream(init_state, config=config, stream_mode="updates"):
                    for delta in chunk.values():
                        if not isinstance(delta, dict):
                            continue
                        for k, v in delta.items():
                            if k in list_fields and isinstance(v, list):
                                merged_state[k].extend(v)
                            else:
                                merged_state[k] = v
            finally:
                unregister_hooks(hook_run_id)

            result = _build_research_result_payload(
                merged_state=merged_state,
                keyword=keyword,
                conversation_id=conversation_id,
                total_elapsed=round(max(0.0, time.time() - started_at), 1),
                session=session,
                hooks=hooks,
            )
            trace_id = telemetry.current_trace_id()
            if trace_id:
                result["trace_id"] = trace_id
            return result
