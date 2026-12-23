"""统一入口网关领域模型、L0 硬规则拦截与 L3 槽位校验（零 I/O 依赖）。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from .disclosure_guard import refusal_for_disclosure_request
from .entity_extraction import extract_entities, extract_exact_identifiers
from .question_context import (
    extract_explicit_titles,
    extract_metadata_filters,
    extract_search_keyword,
    refers_to_previous_question,
)
from .rag_verification import fact_subjects

EntryRoute = Literal[
    "rag",
    "bi",
    "quick_answer",
    "deep_research",
    "mission_followup",
    "mission_stop",
    "clarify",
    "ignore",
]

EntryLayer = Literal["L0", "L1", "L2", "L3"]

RAG_ROUTES: frozenset[EntryRoute] = frozenset({"rag"})
BI_ROUTES: frozenset[EntryRoute] = frozenset({"bi"})
RESEARCH_ROUTES: frozenset[EntryRoute] = frozenset(
    {"quick_answer", "deep_research", "mission_followup", "mission_stop", "clarify", "ignore"}
)
ALL_ENTRY_ROUTES: frozenset[EntryRoute] = RAG_ROUTES | BI_ROUTES | RESEARCH_ROUTES

_EXPLICIT_CMD_RE = re.compile(r"^\s*/(rag|bi|quick|research)\b\s*(.*)$", re.IGNORECASE | re.DOTALL)
_STOP_RE = re.compile(r"^\s*(停止|结束|取消|终止|停一下|不要继续)")
_ACK_RE = re.compile(r"^\s*(好的|好|收到|谢谢|明白|了解|可以|ok|OK)[。.!！]?\s*$")
_BI_HINT_RE = re.compile(
    r"GMV|销售额|销量|营收|毛利率|客单价|转化率|退货率|复购率|同比|环比|趋势|排行|Top\s*\d+|近\s*\d+\s*[天周月]|本月|上月|本周|上周|季度"
)
_RESEARCH_HINT_RE = re.compile(
    r"竞品|市场调研|调研|选品|供货|货源|1688|亚马逊|Amazon|消费者痛点|差评分析|行业趋势|竞争格局"
)
_QUICK_ANSWER_HINT_RE = re.compile(r"搜一下|查一下|最新价格|多少钱|汇率|天气|实时|官网|链接|新闻")
_COMPARISON_RE = re.compile(r"对比|比较|区别|差异|各自|分别")
_MULTI_STEP_RE = re.compile(r"先.{1,40}再(?:沿|据|去|按|结合|核对|说明|判定|决定)")
_VERSION_AUDIT_RE = re.compile(r"版本切换|留痕|旧条款.{0,20}新版")
_FIGURE_REF_RE = re.compile(r"([图表])\s*(0?\d{1,2})(?![0-9])")
_RULE_AND_FIGURE_RE = re.compile(r"适用条件|评审|处置|复核.*并")
_TIME_RANGE_RE = re.compile(
    r"(近\s*\d+\s*[天周月年]|最近\s*\d+\s*[天周月年]|今天|昨日|昨天|本周|上周|本月|上月|本季度|上季度|今年|去年|20\d{2}\s*[年Q\-]\s*\d{0,2})"
)
_GENERIC_RESEARCH_ONLY_RE = re.compile(
    r"^\s*(?:请)?(?:帮我)?(?:做个|做一下|开始|来个)?(?:市场)?(?:调研|分析|选品|查一下|搜一下)(?:一下|吧)?[。.!！?？]*\s*$"
)


@dataclass(frozen=True)
class EntryFilters:
    """入口抽取的结构化检索与问数过滤条件。"""

    channel: str = ""
    category: str = ""
    time_range: str = ""
    include_expired: bool = False

    def to_dict(self) -> dict[str, Any]:
        """序列化为普通字典供下游检索与持久化消费。"""
        return {
            "channel": self.channel,
            "category": self.category,
            "time_range": self.time_range,
            "include_expired": self.include_expired,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> EntryFilters:
        """从字典还原过滤条件。"""
        if not isinstance(raw, dict):
            return cls()
        return cls(
            channel=str(raw.get("channel") or "").strip(),
            category=str(raw.get("category") or "").strip(),
            time_range=str(raw.get("time_range") or "").strip(),
            include_expired=bool(raw.get("include_expired", False)),
        )


@dataclass(frozen=True)
class EntryPlan:
    """统一入口网关产出的只读执行计划（零废弃字段，全部供下游消费）。"""

    raw_query: str
    standalone_query: str
    entities: tuple[str, ...] = ()
    explicit_titles: tuple[str, ...] = ()
    filters: EntryFilters = field(default_factory=EntryFilters)
    target_mission_id: str = ""
    mission_title: str = ""
    route: EntryRoute = "rag"
    needs_multi_hop: bool = False
    clarification_question: str = ""
    mode: Literal["llm", "deterministic", "refused"] = "deterministic"
    refusal_message: str = ""
    used_prior_context: bool = False
    layer: EntryLayer = "L0"
    need_rewrite: bool = False
    confidence: float = 1.0
    missing_slots: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """序列化为可放入 Job payload 的字典。"""
        return {
            "raw_query": self.raw_query,
            "standalone_query": self.standalone_query,
            "entities": list(self.entities),
            "explicit_titles": list(self.explicit_titles),
            "filters": self.filters.to_dict(),
            "target_mission_id": self.target_mission_id,
            "mission_title": self.mission_title,
            "route": self.route,
            "needs_multi_hop": self.needs_multi_hop,
            "clarification_question": self.clarification_question,
            "mode": self.mode,
            "refusal_message": self.refusal_message,
            "used_prior_context": self.used_prior_context,
            "layer": self.layer,
            "need_rewrite": self.need_rewrite,
            "confidence": self.confidence,
            "missing_slots": list(self.missing_slots),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> EntryPlan | None:
        """从 Job payload 字典还原 EntryPlan；非法或空值返回 None。"""
        if not isinstance(raw, dict) or not raw.get("standalone_query"):
            return None
        route = str(raw.get("route") or "rag")
        if route not in ALL_ENTRY_ROUTES:
            route = "rag"
        mode = str(raw.get("mode") or "deterministic")
        if mode not in ("llm", "deterministic", "refused"):
            mode = "deterministic"
        layer = str(raw.get("layer") or "L0")
        if layer not in ("L0", "L1", "L2", "L3"):
            layer = "L0"
        return cls(
            raw_query=str(raw.get("raw_query") or raw.get("standalone_query") or ""),
            standalone_query=str(raw.get("standalone_query") or ""),
            entities=tuple(str(x).strip() for x in (raw.get("entities") or []) if str(x).strip()),
            explicit_titles=tuple(
                str(x).strip() for x in (raw.get("explicit_titles") or []) if str(x).strip()
            ),
            filters=EntryFilters.from_dict(raw.get("filters")),
            target_mission_id=str(raw.get("target_mission_id") or "").strip(),
            mission_title=str(raw.get("mission_title") or "").strip(),
            route=cast(EntryRoute, route),
            needs_multi_hop=bool(raw.get("needs_multi_hop", False)),
            clarification_question=str(raw.get("clarification_question") or "").strip(),
            mode=cast(Literal["llm", "deterministic", "refused"], mode),
            refusal_message=str(raw.get("refusal_message") or "").strip(),
            used_prior_context=bool(raw.get("used_prior_context", False)),
            layer=cast(EntryLayer, layer),
            need_rewrite=bool(raw.get("need_rewrite", False)),
            confidence=float(raw.get("confidence", 1.0)),
            missing_slots=tuple(
                str(x).strip() for x in (raw.get("missing_slots") or []) if str(x).strip()
            ),
        )


def infer_needs_multi_hop(question: str, entities: list[str] | tuple[str, ...]) -> bool:
    """判定问句是否包含多主体、多步推理或对比等多跳复杂度特征。"""
    multi_subject = len(fact_subjects(question)) >= 2
    multi_question = (question.count("？") + question.count("?")) >= 2
    multi_step = bool(_MULTI_STEP_RE.search(question) or _VERSION_AUDIT_RE.search(question))
    rule_and_figure = bool(_FIGURE_REF_RE.search(question) and _RULE_AND_FIGURE_RE.search(question))
    comparison = bool(_COMPARISON_RE.search(question) or len(entities) >= 2)
    return bool(multi_subject or multi_question or multi_step or rule_and_figure or comparison)


def extract_time_range_hint(question: str) -> str:
    """用正则提取问句中出现的时间窗短语。"""
    match = _TIME_RANGE_RE.search(question or "")
    return match.group(1).strip() if match else ""


def merge_unique_strings(
    primary: list[str], extra: list[str], *, limit: int = 8
) -> tuple[str, ...]:
    """保序去重合并字符串列表（不区分大小写去重）。"""
    seen: set[str] = set()
    out: list[str] = []
    for item in (*primary, *extra):
        cleaned = str(item or "").strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            out.append(cleaned)
            if len(out) >= limit:
                break
    return tuple(out)


def check_disclosure_refusal(raw_query: str) -> EntryPlan | None:
    """前置确定性越权外泄检查：命中时直接短路返回，零 LLM 调用。"""
    refusal = refusal_for_disclosure_request(raw_query)
    if not refusal:
        return None
    cleaned = raw_query.strip()
    return EntryPlan(
        raw_query=cleaned,
        standalone_query=cleaned,
        route="ignore",
        mode="refused",
        refusal_message=refusal,
        layer="L0",
        need_rewrite=False,
        confidence=1.0,
    )


def _extract_rule_signals(text: str) -> tuple[tuple[str, ...], tuple[str, ...], EntryFilters, bool]:
    """基于确定性规则一次性提取实体、显式标题、过滤条件与多跳标记。"""
    entities = tuple(extract_entities(text))
    titles = tuple(extract_explicit_titles(text))
    meta = extract_metadata_filters(text)
    filters = EntryFilters(
        channel=str(meta.get("channel") or ""),
        time_range=extract_time_range_hint(text),
        include_expired=bool(meta.get("include_expired", False)),
    )
    needs_multi_hop = infer_needs_multi_hop(text, entities)
    return entities, titles, filters, needs_multi_hop


def match_l0_rule(
    raw_query: str,
    *,
    allowed_routes: frozenset[EntryRoute],
    default_route: EntryRoute = "rag",
    prior_question: str = "",
    active_missions: tuple[dict[str, Any], ...] = (),
) -> EntryPlan | None:
    """L0 确定性硬规则拦截（<5ms，0 Token）：显式指令、停止、确认、精确编码与单通道直问。"""
    text = raw_query.strip()
    if not text:
        return None

    active = [m for m in active_missions if str(m.get("status") or "") == "active"]
    completed = [m for m in active_missions if str(m.get("status") or "") == "completed"]

    if "mission_stop" in allowed_routes and _STOP_RE.match(text) and (active or completed):
        return EntryPlan(
            raw_query=text,
            standalone_query=text,
            target_mission_id=str((active or completed)[0].get("id") or ""),
            route="mission_stop",
            mode="deterministic",
            layer="L0",
            need_rewrite=False,
            confidence=1.0,
        )

    if "ignore" in allowed_routes and _ACK_RE.match(text):
        return EntryPlan(
            raw_query=text,
            standalone_query=text,
            route="ignore",
            mode="deterministic",
            layer="L0",
            need_rewrite=False,
            confidence=1.0,
        )

    cmd_match = _EXPLICIT_CMD_RE.match(text)
    if cmd_match:
        cmd = cmd_match.group(1).lower()
        body = cmd_match.group(2).strip() or text
        cmd_route_map: dict[str, EntryRoute] = {
            "rag": "rag",
            "bi": "bi",
            "quick": "quick_answer",
            "research": "deep_research",
        }
        target_route = cmd_route_map[cmd]
        if target_route in allowed_routes:
            entities, titles, filters, needs_multi_hop = _extract_rule_signals(body)
            title = (
                body.replace("\n", " ")[:60] or "市场调研"
                if target_route == "deep_research"
                else ""
            )
            return EntryPlan(
                raw_query=text,
                standalone_query=body,
                entities=entities,
                explicit_titles=titles,
                filters=filters,
                mission_title=title,
                route=target_route,
                needs_multi_hop=needs_multi_hop,
                mode="deterministic",
                layer="L0",
                need_rewrite=body != text,
                confidence=1.0,
            )

    has_coref = refers_to_previous_question(text)
    entities, titles, filters, needs_multi_hop = _extract_rule_signals(text)

    if len(allowed_routes) == 1 and not has_coref and not prior_question and not needs_multi_hop:
        only_route = next(iter(allowed_routes))
        title = text.replace("\n", " ")[:60] or "市场调研" if only_route == "deep_research" else ""
        return EntryPlan(
            raw_query=text,
            standalone_query=text,
            entities=entities,
            explicit_titles=titles,
            filters=filters,
            mission_title=title,
            route=only_route,
            needs_multi_hop=False,
            mode="deterministic",
            layer="L0",
            need_rewrite=False,
            confidence=1.0,
        )

    exact_codes, exact_figures = extract_exact_identifiers(text)
    if (
        "rag" in allowed_routes
        and not has_coref
        and not prior_question
        and not active
        and (exact_codes or exact_figures or titles)
        and not _BI_HINT_RE.search(text)
        and not _RESEARCH_HINT_RE.search(text)
    ):
        return EntryPlan(
            raw_query=text,
            standalone_query=text,
            entities=entities,
            explicit_titles=titles,
            filters=filters,
            route="rag",
            needs_multi_hop=needs_multi_hop,
            mode="deterministic",
            layer="L0",
            need_rewrite=False,
            confidence=1.0,
        )

    return None


def validate_entry_slots(
    plan: EntryPlan,
    *,
    allowed_routes: frozenset[EntryRoute],
    active_missions: tuple[dict[str, Any], ...] = (),
) -> EntryPlan:
    """L3 必填槽位校验与澄清兜底：缺失关键执行槽位时不盲目派发。"""
    if plan.mode == "refused" or plan.route in ("clarify", "ignore"):
        return plan

    valid_ids = {str(row.get("id") or "") for row in active_missions}
    if plan.route in ("mission_followup", "mission_stop"):
        if not plan.target_mission_id or plan.target_mission_id not in valid_ids:
            if "clarify" in allowed_routes and active_missions:
                return EntryPlan(
                    raw_query=plan.raw_query,
                    standalone_query=plan.standalone_query,
                    entities=plan.entities,
                    explicit_titles=plan.explicit_titles,
                    filters=plan.filters,
                    route="clarify",
                    clarification_question="请说明您要继续或停止哪一个调研任务？",
                    mode=plan.mode,
                    used_prior_context=plan.used_prior_context,
                    layer="L3",
                    need_rewrite=plan.need_rewrite,
                    confidence=plan.confidence,
                    missing_slots=("target_mission_id",),
                )
            if plan.route == "mission_followup" and "deep_research" in allowed_routes:
                title = (
                    plan.mission_title
                    or plan.standalone_query.replace("\n", " ")[:60]
                    or "市场调研"
                )
                return EntryPlan(
                    raw_query=plan.raw_query,
                    standalone_query=plan.standalone_query,
                    entities=plan.entities,
                    explicit_titles=plan.explicit_titles,
                    filters=plan.filters,
                    mission_title=title,
                    route="deep_research",
                    needs_multi_hop=plan.needs_multi_hop,
                    mode=plan.mode,
                    used_prior_context=plan.used_prior_context,
                    layer="L3",
                    need_rewrite=plan.need_rewrite,
                    confidence=plan.confidence,
                )

    if plan.route == "deep_research" and "clarify" in allowed_routes:
        keyword = extract_search_keyword(plan.standalone_query)
        if _GENERIC_RESEARCH_ONLY_RE.match(plan.standalone_query) or len(keyword) < 2:
            return EntryPlan(
                raw_query=plan.raw_query,
                standalone_query=plan.standalone_query,
                entities=plan.entities,
                explicit_titles=plan.explicit_titles,
                filters=plan.filters,
                route="clarify",
                clarification_question="请补充具体的调研品类、商品型号或目标平台，以便为您启动调研。",
                mode=plan.mode,
                used_prior_context=plan.used_prior_context,
                layer="L3",
                need_rewrite=plan.need_rewrite,
                confidence=plan.confidence,
                missing_slots=("research_target",),
            )

    return plan


def deterministic_entry_plan(
    raw_query: str,
    *,
    allowed_routes: frozenset[EntryRoute],
    default_route: EntryRoute = "rag",
    prior_question: str = "",
    active_missions: tuple[dict[str, Any], ...] = (),
) -> EntryPlan:
    """无 LLM、涉密禁外发或模型失败时的纯确定性入口解析。"""
    text = raw_query.strip()
    used_prior = False
    standalone = text
    need_rewrite = False
    if prior_question and refers_to_previous_question(text):
        standalone = f"{prior_question.strip()} {text}".strip()
        used_prior = True
        need_rewrite = True

    entities, titles, filters, needs_multi_hop = _extract_rule_signals(standalone)

    active = [m for m in active_missions if str(m.get("status") or "") == "active"]
    completed = [m for m in active_missions if str(m.get("status") or "") == "completed"]
    target_mission_id = ""
    mission_title = ""
    route: EntryRoute = (
        default_route if default_route in allowed_routes else next(iter(allowed_routes))
    )

    if "mission_stop" in allowed_routes and _STOP_RE.match(text) and (active or completed):
        route = "mission_stop"
        target_mission_id = str((active or completed)[0].get("id") or "")
    elif "ignore" in allowed_routes and _ACK_RE.match(text):
        route = "ignore"
    elif "mission_followup" in allowed_routes and active:
        route = "mission_followup"
        target_mission_id = str(active[0].get("id") or "")
    elif "mission_followup" in allowed_routes and completed and refers_to_previous_question(text):
        route = "mission_followup"
        target_mission_id = str(completed[0].get("id") or "")
    elif len(allowed_routes) > 1:
        if "bi" in allowed_routes and _BI_HINT_RE.search(standalone):
            route = "bi"
        elif "deep_research" in allowed_routes and _RESEARCH_HINT_RE.search(standalone):
            route = "deep_research"
            mission_title = text.replace("\n", " ")[:60] or "市场调研"
        elif "quick_answer" in allowed_routes and _QUICK_ANSWER_HINT_RE.search(standalone):
            route = "quick_answer"
        elif "rag" in allowed_routes:
            route = "rag"
        elif "deep_research" in allowed_routes:
            route = "deep_research"
            mission_title = text.replace("\n", " ")[:60] or "市场调研"
    elif route == "deep_research":
        mission_title = text.replace("\n", " ")[:60] or "市场调研"

    plan = EntryPlan(
        raw_query=text,
        standalone_query=standalone,
        entities=entities,
        explicit_titles=titles,
        filters=filters,
        target_mission_id=target_mission_id,
        mission_title=mission_title,
        route=route,
        needs_multi_hop=needs_multi_hop,
        mode="deterministic",
        used_prior_context=used_prior,
        layer="L0",
        need_rewrite=need_rewrite,
        confidence=0.8,
    )
    return validate_entry_slots(
        plan,
        allowed_routes=allowed_routes,
        active_missions=active_missions,
    )
