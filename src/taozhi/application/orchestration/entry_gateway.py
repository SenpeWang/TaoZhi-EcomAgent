"""跨入口统一级联网关（L0-L3 Cascading Entry Gateway）。

采用漏斗式多级级联架构：
- L0 确定性硬规则层（<5ms，0 Token）：越权拦截、显式命令、停止/确认、精确编码与单通道直问；
- L1 向量语义路由层（10-30ms，0 LLM Token）：高置信余弦相似度拦截高频常规流量，支持飞轮回灌锚点；
- L2 快模型 Structured Outputs 网关（300-600ms）：仅处理灰区、多轮指代与复合意图，具备 need_rewrite 防过度改写与零废弃 reason 字段；
- L3 槽位校验与澄清兜底：缺失关键执行槽位时自动转为 clarify 反问，杜绝盲目派发。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any

import numpy as np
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
    match_l0_rule,
    merge_unique_strings,
    validate_entry_slots,
)
from taozhi.domain.interfaces.model_runtime import ModelTier, get_model_runtime
from taozhi.domain.interfaces.rag import get_rag_ports
from taozhi.domain.privacy import redact
from taozhi.domain.question_context import (
    extract_explicit_titles,
    extract_metadata_filters,
    refers_to_previous_question,
)

from .prompts import ORCHESTRATION_PROMPTS

_DEFAULT_SEMANTIC_ANCHORS: dict[EntryRoute, tuple[str, ...]] = {
    "rag": (
        "退货退款售后政策与时效规定是什么",
        "商品型号规格参数材质与适配说明",
        "内部运营制度条款与违规处罚标准",
        "发货时效保修质保与客服处理流程",
    ),
    "bi": (
        "查询近7天各渠道GMV销售额与销量趋势",
        "本月天猫与京东客单价同比环比数据",
        "查看各品类毛利率与退货率排行榜",
        "统计上季度营收与复购率指标明细",
    ),
    "quick_answer": (
        "查一下当前最新汇率或实时官网价格",
        "搜一下某品牌官方发布的最新产品售价",
        "快速查询一条外部公开事实或最新新闻",
    ),
    "deep_research": (
        "调研某品类电商市场竞争格局与消费者差评痛点",
        "分析亚马逊与1688货源比价并给出选品建议",
        "深度对比多个竞品卖点价格带与供应链成本",
    ),
}


class EntryGatewaySchema(BaseModel):
    """L2 快模型结构化输出契约：字段声明顺序即生成顺序，无废弃 reason 字段。"""

    need_rewrite: bool = Field(
        default=False,
        description="是否需要结合历史上下文改写；原句已独立清晰时必须为 false",
    )
    standalone_query: str = Field(
        min_length=1,
        max_length=1000,
        description="结合历史上下文补全指代后的独立完整问句；need_rewrite=false 时原样保留原句",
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
    use_semantic_router: bool = True


class SemanticRouteIndex:
    """L1 轻量向量语义路由索引：高置信拦截高频常规流量，并支持飞轮回灌新锚点。"""

    def __init__(
        self,
        *,
        high_threshold: float = 0.85,
        margin_threshold: float = 0.08,
    ) -> None:
        """初始化向量路由阈值、默认锚点样本与线程安全缓存。"""
        self.high_threshold = high_threshold
        self.margin_threshold = margin_threshold
        self._lock = threading.Lock()
        self._anchors: dict[EntryRoute, list[str]] = {
            route: list(samples) for route, samples in _DEFAULT_SEMANTIC_ANCHORS.items()
        }
        self._cached_routes: tuple[EntryRoute, ...] = ()
        self._cached_matrix: np.ndarray | None = None

    def register_anchors(self, route: EntryRoute, samples: list[str] | tuple[str, ...]) -> int:
        """将 L2 高质量验证样本回灌至 L1 锚点库并失效旧向量缓存，返回实际新增条数。"""
        added = 0
        with self._lock:
            bucket = self._anchors.setdefault(route, [])
            existing = {item.strip() for item in bucket}
            for sample in samples:
                cleaned = str(sample or "").strip()
                if cleaned and cleaned not in existing:
                    bucket.append(cleaned)
                    existing.add(cleaned)
                    added += 1
            if added > 0:
                self._cached_matrix = None
                self._cached_routes = ()
        return added

    def reset_anchors(self) -> None:
        """恢复默认锚点库并清空向量缓存（供测试隔离使用）。"""
        with self._lock:
            self._anchors = {
                route: list(samples) for route, samples in _DEFAULT_SEMANTIC_ANCHORS.items()
            }
            self._cached_matrix = None
            self._cached_routes = ()

    def _ensure_matrix(self, encoder: Any) -> tuple[tuple[EntryRoute, ...], np.ndarray]:
        """懒加载并归一化全部锚点句向量矩阵。"""
        with self._lock:
            if self._cached_matrix is not None and self._cached_routes:
                return self._cached_routes, self._cached_matrix
            routes: list[EntryRoute] = []
            passages: list[str] = []
            for route, samples in self._anchors.items():
                for sample in samples:
                    routes.append(route)
                    passages.append(sample)
        vectors = np.asarray(encoder.encode_passages(passages), dtype=np.float32)
        if vectors.ndim != 2 or vectors.shape[0] != len(routes):
            raise ValueError("invalid anchor embedding matrix")
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        normalized = vectors / np.maximum(norms, 1e-12)
        route_tuple = tuple(routes)
        with self._lock:
            self._cached_routes = route_tuple
            self._cached_matrix = normalized
        return route_tuple, normalized

    def match(
        self,
        query: str,
        *,
        allowed_routes: frozenset[EntryRoute],
        encoder: Any | None = None,
    ) -> tuple[EntryRoute, float] | None:
        """在允许路由集合内计算余弦相似度；仅高于高阈值且显著领先次优路由时返回命中。"""
        candidates = [r for r in self._anchors if r in allowed_routes]
        if len(candidates) < 2:
            return None
        active_encoder = encoder
        if active_encoder is None:
            try:
                active_encoder = get_rag_ports().embeddings
            except Exception:
                return None
        try:
            anchor_routes, matrix = self._ensure_matrix(active_encoder)
            q_vec = np.asarray(active_encoder.encode_query(query), dtype=np.float32).reshape(-1)
            q_norm = float(np.linalg.norm(q_vec))
            if q_norm <= 1e-12 or q_vec.shape[0] != matrix.shape[1]:
                return None
            sims = matrix @ (q_vec / q_norm)
        except Exception as exc:
            telemetry.record_diagnostic("orchestration.entry_gateway.l1", "skipped", exc)
            return None

        best_per_route: dict[EntryRoute, float] = {}
        for idx, route in enumerate(anchor_routes):
            if route not in allowed_routes:
                continue
            score = float(sims[idx])
            if route not in best_per_route or score > best_per_route[route]:
                best_per_route[route] = score

        if not best_per_route:
            return None
        ranked = sorted(best_per_route.items(), key=lambda pair: pair[1], reverse=True)
        top_route, top_score = ranked[0]
        second_score = ranked[1][1] if len(ranked) > 1 else 0.0
        if top_score >= self.high_threshold and (top_score - second_score) >= self.margin_threshold:
            return top_route, round(top_score, 4)
        return None


_SEMANTIC_ROUTER = SemanticRouteIndex()


def get_semantic_router() -> SemanticRouteIndex:
    """返回全局共享的 L1 向量语义路由索引。"""
    return _SEMANTIC_ROUTER


def register_semantic_anchors(route: EntryRoute, samples: list[str] | tuple[str, ...]) -> int:
    """将 L2 高质量验证样本回灌至全局 L1 语义路由锚点库。"""
    return _SEMANTIC_ROUTER.register_anchors(route, samples)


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


def _try_l1_semantic(req: EntryRequest, allowed: frozenset[EntryRoute]) -> EntryPlan | None:
    """尝试在 L1 向量语义层直接拦截无指代、无多跳的常规自然语言请求。"""
    if (
        not req.use_semantic_router
        or len(allowed) <= 1
        or req.prior_question
        or req.conversation_digest
        or req.active_missions
    ):
        return None
    text = req.raw_query.strip()
    if refers_to_previous_question(text):
        return None
    entities = tuple(extract_entities(text))
    if infer_needs_multi_hop(text, entities):
        return None
    hit = _SEMANTIC_ROUTER.match(text, allowed_routes=allowed)
    if hit is None:
        return None
    route, score = hit
    titles = tuple(extract_explicit_titles(text))
    rule_filters = extract_metadata_filters(text)
    filters = EntryFilters(
        channel=str(rule_filters.get("channel") or ""),
        time_range=extract_time_range_hint(text),
        include_expired=bool(rule_filters.get("include_expired", False)),
    )
    title = text.replace("\n", " ")[:60] or "市场调研" if route == "deep_research" else ""
    plan = EntryPlan(
        raw_query=text,
        standalone_query=text,
        entities=entities,
        explicit_titles=titles,
        filters=filters,
        mission_title=title,
        route=route,
        needs_multi_hop=False,
        mode="deterministic",
        used_prior_context=False,
        layer="L1",
        need_rewrite=False,
        confidence=score,
    )
    return validate_entry_slots(
        plan,
        allowed_routes=allowed,
        active_missions=req.active_missions,
    )


def resolve_entry(req: EntryRequest) -> EntryPlan:
    """统一级联入口网关主入口：L0 硬规则 -> L1 向量路由 -> L2 快模型网关 -> L3 槽位校验。"""
    refused = check_disclosure_refusal(req.raw_query)
    if refused is not None:
        return refused

    allowed = req.allowed_routes or ALL_ENTRY_ROUTES
    l0_hit = match_l0_rule(
        req.raw_query,
        allowed_routes=allowed,
        default_route=req.default_route,
        prior_question=req.prior_question,
        active_missions=req.active_missions,
    )
    if l0_hit is not None:
        return validate_entry_slots(
            l0_hit,
            allowed_routes=allowed,
            active_missions=req.active_missions,
        )

    l1_hit = _try_l1_semantic(req, allowed)
    if l1_hit is not None:
        return l1_hit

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

    raw_text = req.raw_query.strip()
    need_rewrite = bool(parsed.need_rewrite)
    standalone = (parsed.standalone_query.strip() or raw_text) if need_rewrite else raw_text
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

    plan = EntryPlan(
        raw_query=raw_text,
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
        layer="L2",
        need_rewrite=need_rewrite,
        confidence=0.9,
    )
    return validate_entry_slots(
        plan,
        allowed_routes=allowed,
        active_missions=req.active_missions,
    )


__all__ = [
    "EntryGatewaySchema",
    "EntryRequest",
    "SemanticRouteIndex",
    "get_semantic_router",
    "register_semantic_anchors",
    "resolve_entry",
]
