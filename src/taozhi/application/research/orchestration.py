"""调研 Lead 编排辅助：任务规约、提示渲染与结构化决策。"""
from __future__ import annotations

from taozhi.domain import telemetry

import json
import uuid
from typing import Any, Dict, List, Optional, Tuple

from taozhi.domain.interfaces.model_runtime import ModelTier, get_model_runtime
from taozhi.domain.question_context import extract_search_keyword
from taozhi.domain.agent_catalog import agent_display_name
from taozhi.domain.research import WEB_TOOLS, ResearchScope, SubagentTaskSpec
from taozhi.domain.text_guard import sanitize
from .hooks import RuntimeHooks, make_failover_emitter
from .prompts import RESEARCH_PROMPTS
from .schemas import AutonomousAgentState, LeadDecisionSchema, LeadSubtaskSchema



def default_fallback_tasks(keyword: str, scope: ResearchScope, steering: List[str]) -> List[SubagentTaskSpec]:
    """当调研协调员结构化决策解析失败且黑板尚无证据时的安全起步任务生成。"""
    steer_suffix = f" {' '.join(steering[-2:])}".strip() if steering else ""
    base_query = f"{keyword} {steer_suffix}".strip()
    tasks = [
        SubagentTaskSpec(
            task_id="sub_web_init",
            role="research.market_intelligence",
            goal=f"检索并提炼【{keyword}】的全网主流定价、热销卖点与消费者高频差评痛点",
            suggested_tools=tuple(t for t in WEB_TOOLS if t in scope.allowed_tools),
            seed_queries=(base_query,),
            channel_hint="web",
        )
    ]
    if scope.needs_sourcing:
        if "search_1688" in scope.allowed_tools:
            tasks.append(
                SubagentTaskSpec(
                    task_id="sub_1688_init",
                    role="research.sourcing",
                    goal=f"核查【{keyword}】在1688源头工厂的一手出厂价梯度、MOQ起订量与核心产区",
                    suggested_tools=("search_1688",),
                    seed_queries=(extract_search_keyword(keyword) or keyword,),
                    channel_hint="sourcing",
                )
            )
        if "search_amazon" in scope.allowed_tools:
            tasks.append(
                SubagentTaskSpec(
                    task_id="sub_amz_init",
                    role="research.amazon_benchmark",
                    goal=f"核查【{keyword}】在Amazon全球站的美元定价带、星级评价与跨境机会",
                    suggested_tools=("search_amazon",),
                    seed_queries=(extract_search_keyword(keyword) or keyword,),
                    channel_hint="sourcing",
                )
            )
    return tasks


def serialize_task(spec: SubagentTaskSpec) -> Dict[str, Any]:
    """将领域子任务规约序列化为 LangGraph 可持久化字典。"""
    return {
        "task_id": spec.task_id,
        "role": spec.role,
        "goal": spec.goal,
        "suggested_tools": list(spec.suggested_tools),
        "seed_queries": list(spec.seed_queries),
        "channel_hint": spec.channel_hint,
        "output_format": spec.output_format,
        "source_guidance": spec.source_guidance,
        "boundaries": spec.boundaries,
        "expected_evidence": spec.expected_evidence,
        "model_tier": spec.model_tier,
    }


def deserialize_task(raw: Dict[str, Any]) -> SubagentTaskSpec:
    """将检查点中的任务字典反序列化为领域子任务规约。"""
    return SubagentTaskSpec(
        task_id=str(raw.get("task_id") or f"sub_{uuid.uuid4().hex[:6]}"),
        role=raw["role"],
        goal=str(raw.get("goal") or "收集客观市场事实"),
        suggested_tools=tuple(str(x) for x in (raw.get("suggested_tools") or [])),
        seed_queries=tuple(str(x) for x in (raw.get("seed_queries") or [])),
        channel_hint=str(raw.get("channel_hint") or "auto"),
        output_format=str(raw.get("output_format") or "findings_summary + key_metrics + gaps_or_errors 三段式结论"),
        source_guidance=str(raw.get("source_guidance") or "优先官方/规格/平台原始页面，保留 URL 与数据时间"),
        boundaries=str(raw.get("boundaries") or "只覆盖本目标，不重复其他子任务，不补充未授权渠道"),
        expected_evidence=str(raw.get("expected_evidence") or "可核对的来源、关键数字与缺口"),
        model_tier=str(raw.get("model_tier") or "fast"),
    )


def build_lead_prompt(
    *,
    keyword: str,
    query: str,
    newly_arrived: List[str],
    all_inbox: List[str],
    notices: List[str],
    mcp_specs: List[Dict[str, Any]],
    remaining_turns: int,
    remaining_sec: float,
    max_parallel_subagents: int,
    remaining_coordinator_calls: int,
    active_ev: List[Dict[str, Any]],
    memory_block: str,
    working_block: str,
    context_note: str,
    evidence_total: int,
) -> Tuple[str, str]:
    """渲染主协调代理本轮调度决策提示词，清洗外部摘要防止间接提示注入。"""
    ev_digest = [
        {
            "evidence_id": ev.get("evidence_id"),
            "role": agent_display_name(ev["role"]),
            "channel": ev.get("channel"),
            "status": ev.get("status"),
            "summary": sanitize(str(ev.get("summary", "")))[:500],
            "key_metrics": ev.get("key_metrics", [])[:8],
            "gaps_or_errors": ev.get("gaps_or_errors", [])[:5],
        }
        for ev in active_ev
    ]
    steer_note = f"最新动态干预指令（必须优先响应）：{newly_arrived}\n" if newly_arrived else ""
    all_steer_note = f"累计干预指令：{all_inbox}\n" if all_inbox else ""
    notice_note = f"上轮领域守卫拦截提示：{notices}\n" if notices else ""
    system, user = RESEARCH_PROMPTS.render(
        "research.lead.decision",
        {
            "keyword": keyword,
            "query": query,
            "steer_block": f"{steer_note}{all_steer_note}{notice_note}",
            "mcp_specs": json.dumps(mcp_specs, ensure_ascii=False),
            "remaining_turns": remaining_turns,
            "remaining_sec": f"{remaining_sec:.1f}",
            "max_parallel_subagents": max_parallel_subagents,
            "remaining_coordinator_calls": remaining_coordinator_calls,
            "evidence_count": int(evidence_total),
            "evidence_json": json.dumps(ev_digest, ensure_ascii=False),
            "memory_block": memory_block,
            "working_block": working_block,
            "context_note": context_note,
        },
    )
    return system or "", user or ""


def decide_lead_action(
    *,
    state: AutonomousAgentState,
    hooks: RuntimeHooks,
    system: str,
    prompt: str,
    keyword: str,
    scope: ResearchScope,
    all_inbox: List[str],
    outline: List[str],
    active_ev: List[Dict[str, Any]],
) -> Tuple[LeadDecisionSchema, List[Dict[str, Any]], str]:
    """调用调研协调员模型获取结构化规划，解析失败时降级至安全规则决策。"""
    planning_error = None
    parsed: Optional[LeadDecisionSchema] = None
    route_events: List[Dict[str, Any]] = []
    last_ep = ""
    with get_model_runtime().client(on_attempt=hooks.model_call_observer("research.orchestrator")) as llm, get_model_runtime().route_audit_scope(
        preferred_endpoint_id=str(state.get("active_llm_endpoint") or "") or None,
        on_failover=make_failover_emitter(hooks),
    ) as route_rec:
        try:
            raw_decision = llm.chat_json(
                prompt=prompt,
                schema=LeadDecisionSchema,
                tier=ModelTier.FAST,
                system=system,
                retries=2,
            )
            if isinstance(raw_decision, LeadDecisionSchema):
                parsed = raw_decision
            elif isinstance(raw_decision, dict) and raw_decision.get("action"):
                parsed = LeadDecisionSchema.model_validate(raw_decision)
        except Exception as exc:
            planning_error = exc
        route_events = route_rec.snapshot()
        last_ep = route_rec.last_active_endpoint

    if parsed is None:
        telemetry.record_diagnostic("workflow.plan", "fallback", planning_error)
        if not active_ev:
            parsed = LeadDecisionSchema(
                action="spawn_subagent",
                thought="调研协调员结构化输出降级，按当前合法工具边界并发启动基础调研子智能体",
                outline=outline or ["市场需求与消费者痛点分析", "产品价格带与竞争格局", "供应链成本与选品建议"],
                subtasks=[
                    LeadSubtaskSchema(
                        role=t.role,
                        goal=t.goal,
                        suggested_tools=list(t.suggested_tools),
                        seed_queries=list(t.seed_queries),
                        channel_hint="sourcing" if t.channel_hint == "sourcing" else "web",
                    )
                    for t in default_fallback_tasks(keyword, scope, all_inbox)
                ],
            )
        else:
            parsed = LeadDecisionSchema(
                action="finalize_report",
                thought="调研协调员结构化输出降级，基于黑板既有有效证据收敛生成研报",
                outline=outline or ["市场需求与竞品格局", "多渠道数据汇总", "选品与操盘建议"],
            )
    return parsed, route_events, last_ep
