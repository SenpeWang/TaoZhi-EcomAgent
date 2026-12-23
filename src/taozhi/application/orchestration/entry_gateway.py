"""跨入口统一网关（Unified Entry Gateway）。

将查询改写（指代消解）、实体与元数据过滤条件抽取、路由裁决合并为单次快模型结构化输出：
- 字段按因果顺序排列：standalone_query -> entities/titles/filters -> mission -> route；
- 彻底去掉废弃的 reason 草稿字段，前置业务字段同时承担隐式 CoT 并被下游 100% 复用；
- 涉密/禁外发（allow_external_llm=False）或命中越权拦截时严格零外部 LLM 调用。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field

from taozhi.domain import telemetry
from taozhi.domain.entity_extraction import extract_entities
from taozhi.domain.entry_gateway import (
    ALL_ENTRY_ROUTES,
    EntryFilters,
    EntryPlan,
    EntryRoute,
    check_disclosure_refusal,
    deterministic_entry_plan,
    extract_time_range_hint,
    infer_needs_multi_hop,
    merge_unique_strings,
)
from taozhi.domain.interfaces.model_runtime import ModelTier, get_model_runtime
from taozhi.domain.privacy import redact
from taozhi.domain.question_context import extract_explicit_titles, extract_metadata_filters

from .prompts import ORCHESTRATION_PROMPTS


class EntryGatewaySchema(BaseModel):
    """单次快模型结构化输出契约：字段声明顺序即生成顺序，无废弃 reason 字段。"""

    standalone_query: str = Field(
        min_length=1,
        max_length=1000,
        description="结合历史上下文补全指代后的独立完整问句",
    )
    entities: list[str] = Field(
        default_factory=list,
        max_length=8,
        description="抽取的商品型号、编码或核心实体标识",
    )
    explicit_titles: list[str] = Field(
        default_factory=list,
        max_length=5,
        description="抽取的明确文档或制度标题（不含书名号）",
    )
    channel: str = Field(default="", max_length=64, description="显式业务渠道（如天猫/京东/线下）")
    category: str = Field(default="", max_length=64, description="显式商品类目或业务域")
    time_range: str = Field(default="", max_length=64, description="显式时间窗口（如近7天/本月）")
    include_expired: bool = Field(
        default=False,
        description="是否明确询问旧版、历史或已废止规则",
    )
    target_mission_id: str = Field(
        default="",
        max_length=128,
        description="mission_followup 或 mission_stop 时的目标 Mission 编号",
    )
    mission_title: str = Field(
        default="",
        max_length=120,
        description="deep_research 时的简短调研标题",
    )
    route: EntryRoute = Field(description="基于前序字段事实做出的最终路由裁决")
    needs_multi_hop: bool = Field(
        default=False,
        description="是否需要多主体对比、多步推理或多子查询拆解",
    )
    clarification_question: str = Field(
        default="",
        max_length=300,
        description="仅 route=clarify 时向用户反问的简短澄清问题",
    )


@dataclass(frozen=True)
class EntryRequest:
    """统一入口网关输入请求。"""

    raw_query: str
    allowed_routes: frozenset[EntryRoute] = ALL_ENTRY_ROUTES
    default_route: EntryRoute = "rag"
    prior_question: str = ""
    conversation_digest: str = ""
    active_missions: tuple[dict[str, Any], ...] = ()
    allow_external_llm: bool = True
    use_model: bool = True


def _format_missions(missions: tuple[dict[str, Any], ...]) -> str:
    """将当前会话的调研 Mission 摘要格式化为提示词列表。"""
    if not missions:
        return "（无）"
    lines = [
        f"- {row.get('id', '')} | {row.get('status', '')} | {row.get('title', '')}"
        for row in missions[:20]
    ]
    return "\n".join(lines)


def _normalize_route(
    route: EntryRoute,
    *,
    allowed_routes: frozenset[EntryRoute],
    default_route: EntryRoute,
) -> EntryRoute:
    """将模型输出的路由收敛到当前入口允许的路由集合内。"""
    if route in allowed_routes:
        return route
    if default_route in allowed_routes:
        return default_route
    return next(iter(allowed_routes))


def _validate_mission_id(mission_id: str, missions: tuple[dict[str, Any], ...]) -> str:
    """校验目标 Mission 编号必须归属当前会话，否则置空。"""
    cleaned = mission_id.strip()
    if not cleaned:
        return ""
    valid_ids = {str(row.get("id") or "") for row in missions}
    return cleaned if cleaned in valid_ids else ""


def resolve_entry(req: EntryRequest) -> EntryPlan:
    """统一入口网关主入口：安全拦截 -> 零外发降级 -> 单次快模型 -> 后校验补齐。"""
    refused = check_disclosure_refusal(req.raw_query)
    if refused is not None:
        return refused

    allowed = req.allowed_routes or ALL_ENTRY_ROUTES
    fallback = deterministic_entry_plan(
        req.raw_query,
        allowed_routes=allowed,
        default_route=req.default_route,
        prior_question=req.prior_question,
        active_missions=req.active_missions,
    )

    if not req.allow_external_llm or not req.use_model:
        return fallback

    system, user = ORCHESTRATION_PROMPTS.render(
        "orchestration.entry_gateway",
        {
            "allowed_routes": ", ".join(sorted(allowed)),
            "default_route": req.default_route,
            "raw_query": redact(req.raw_query[:4000]),
            "prior_question": redact(req.prior_question[:1000]) if req.prior_question else "（无）",
            "conversation_digest": req.conversation_digest[:1500]
            if req.conversation_digest
            else "（无）",
            "missions": _format_missions(req.active_missions),
        },
    )

    try:
        with get_model_runtime().client() as llm:
            raw = llm.chat_json(
                prompt=user or "",
                schema=EntryGatewaySchema,
                tier=ModelTier.FAST,
                system=system or "",
                retries=1,
                max_tokens=512,
            )
        parsed = (
            raw if isinstance(raw, EntryGatewaySchema) else EntryGatewaySchema.model_validate(raw)
        )
    except Exception as exc:
        telemetry.record_diagnostic("orchestration.entry_gateway", "fallback", exc)
        return fallback

    standalone = parsed.standalone_query.strip() or req.raw_query.strip()
    route = _normalize_route(
        parsed.route,
        allowed_routes=allowed,
        default_route=req.default_route,
    )
    target_mission_id = _validate_mission_id(parsed.target_mission_id, req.active_missions)
    if route in ("mission_followup", "mission_stop") and not target_mission_id:
        if route == "mission_followup" and "deep_research" in allowed:
            route = "deep_research"
        else:
            route = _normalize_route(
                req.default_route,
                allowed_routes=allowed,
                default_route=req.default_route,
            )

    entities = merge_unique_strings(parsed.entities, extract_entities(standalone), limit=8)
    explicit_titles = merge_unique_strings(
        parsed.explicit_titles, extract_explicit_titles(standalone), limit=5
    )
    rule_filters = extract_metadata_filters(standalone)
    filters = EntryFilters(
        channel=parsed.channel.strip() or str(rule_filters.get("channel") or ""),
        category=parsed.category.strip(),
        time_range=parsed.time_range.strip() or extract_time_range_hint(standalone),
        include_expired=bool(parsed.include_expired or rule_filters.get("include_expired", False)),
    )
    needs_multi_hop = bool(parsed.needs_multi_hop or infer_needs_multi_hop(standalone, entities))
    mission_title = parsed.mission_title.strip()
    if route == "deep_research" and not mission_title:
        mission_title = standalone.replace("\n", " ")[:60] or "市场调研"

    return EntryPlan(
        raw_query=req.raw_query.strip(),
        standalone_query=standalone,
        entities=entities,
        explicit_titles=explicit_titles,
        filters=filters,
        target_mission_id=target_mission_id,
        mission_title=mission_title,
        route=route,
        needs_multi_hop=needs_multi_hop,
        clarification_question=parsed.clarification_question.strip() if route == "clarify" else "",
        mode="llm",
        used_prior_context=bool(req.prior_question or req.conversation_digest),
    )


__all__ = ["EntryGatewaySchema", "EntryRequest", "resolve_entry"]
