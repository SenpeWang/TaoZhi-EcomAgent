"""知识问答查询规划节点：上下文指代消解、复合子查询拆解与快路径判断。"""

from __future__ import annotations

import json
import re
import time
from typing import Literal

from pydantic import BaseModel, Field

from taozhi import config as taozhi_config
from taozhi.application.common.task_guard import (
    authorized_running_task,
    empty_token_usage,
    merge_token_usage,
    validate_task_execution,
)
from taozhi.domain import telemetry
from taozhi.domain.entity_extraction import extract_entities
from taozhi.domain.entry_gateway import EntryPlan, merge_unique_strings
from taozhi.domain.interfaces.memory import get_memory_system
from taozhi.domain.interfaces.rag import get_rag_ports
from taozhi.domain.observability import usage_scope
from taozhi.domain.privacy import redact
from taozhi.domain.question_context import (
    extract_explicit_titles,
    extract_metadata_filters,
    refers_to_previous_question,
)
from taozhi.domain.rag_verification import fact_subjects

from .phases import RagPhase, is_external_llm_allowed
from .prompts import RAG_PROMPTS
from .state import State

_COMPARISON_RE = re.compile(r"对比|比较|区别|差异|各自|分别")
_MULTI_STEP_RE = re.compile(r"先.{1,40}再(?:沿|据|去|按|结合|核对|说明|判定|决定)")
_VERSION_AUDIT_RE = re.compile(r"版本切换|留痕|旧条款.{0,20}新版")
_PROCEDURAL_RE = re.compile(r"步骤|流程|如何操作|怎么操作|故障排查|排障|带教")
_POLICY_RE = re.compile(r"退货|退款|保修|质保|制度|政策|违规|违禁|赔偿|条款")
_DEFINITION_RE = re.compile(r"什么是|什么叫|的定义|的含义|是什么意思")
_FINANCE_RE = re.compile(r"财务|毛利|利润|成本|底价|结算|对账|分摊|账期")
_NON_FINANCE_RE = re.compile(
    r"切幅|尺寸|规格|参数|型号|兼容|适配|保修|质保|退货|退款|发货|交期|操作"
)
_FIGURE_REF_RE = re.compile(r"([图表])\s*(0?\d{1,2})(?![0-9])")
_RULE_AND_FIGURE_RE = re.compile(r"适用条件|评审|处置|复核.*并")


class QueryPlanOutput(BaseModel):
    """查询规划器结构化输出契约。"""

    standalone_query: str = Field(min_length=1, max_length=1000)
    sub_queries: list[str] = Field(min_length=1, max_length=3)
    query_type: Literal["factoid", "comparison", "procedural", "policy", "definition"] = "factoid"
    needs_multi_hop: bool = False


def _infer_query_type(question: str, entities: list[str]) -> tuple[str, bool]:
    """根据问题语义、实体数与复合子问线索判定查询类别与多跳复杂度。"""
    multi_subject = len(fact_subjects(question)) >= 2
    multi_question = (question.count("？") + question.count("?")) >= 2
    multi_step = bool(_MULTI_STEP_RE.search(question) or _VERSION_AUDIT_RE.search(question))
    rule_and_figure = bool(_FIGURE_REF_RE.search(question) and _RULE_AND_FIGURE_RE.search(question))
    needs_multi_hop = bool(multi_subject or multi_question or multi_step or rule_and_figure)
    if _COMPARISON_RE.search(question) or len(entities) >= 2:
        return "comparison", True
    if _DEFINITION_RE.search(question):
        return "definition", needs_multi_hop
    if _PROCEDURAL_RE.search(question):
        return "procedural", needs_multi_hop
    if _POLICY_RE.search(question):
        return "policy", needs_multi_hop
    return "factoid", needs_multi_hop


def _default_sub_queries(question: str, explicit_titles: list[str]) -> list[str]:
    """为规则与图表复合查询补充定向图表子查询，保证双主题均可进入候选池。"""
    if not (_FIGURE_REF_RE.search(question) and _RULE_AND_FIGURE_RE.search(question)):
        return [question]
    figs = list(dict.fromkeys(f"{kind}{num}" for kind, num in _FIGURE_REF_RE.findall(question)))
    title_prefix = " ".join(f"《{t}》" for t in explicit_titles[:2])
    figure_query = f"{title_prefix} {' '.join(figs)} 读数 表01".strip()
    if figure_query and figure_query != question:
        return [question, figure_query]
    return [question]


def _is_finance_only(question: str) -> bool:
    """识别纯粹财务经营类提问，供检索阶段执行财务证据门禁。"""
    return bool(_FINANCE_RE.search(question)) and not _NON_FINANCE_RE.search(question)


def _needs_llm_plan(question: str, entities: list[str], needs_multi_hop: bool) -> bool:
    """判定是否需要调用轻量模型进行指代补全或复合子查询拆解。"""
    return bool(refers_to_previous_question(question) or len(entities) >= 2 or needs_multi_hop)


def plan_query(state: State) -> dict:
    """解析查询意图、按需通过轻量规划生成检索子查询，涉密/禁外发零外部调用。"""
    principal, job = validate_task_execution(state, "理解问题与规划检索", 10)
    question = job["question"]
    conversation_id = str(job.get("conversation_id") or "")
    entry_plan = EntryPlan.from_dict(state.get("entry_plan"))
    base_query = entry_plan.standalone_query if entry_plan is not None else question
    entities = list(
        merge_unique_strings(
            list(entry_plan.entities) if entry_plan is not None else [],
            extract_entities(base_query),
            limit=8,
        )
    )
    explicit_titles = list(
        merge_unique_strings(
            list(entry_plan.explicit_titles) if entry_plan is not None else [],
            extract_explicit_titles(base_query),
            limit=5,
        )
    )
    query_type, inferred_multi_hop = _infer_query_type(base_query, entities)
    needs_multi_hop = bool(
        inferred_multi_hop or (entry_plan.needs_multi_hop if entry_plan is not None else False)
    )
    finance_only = _is_finance_only(base_query)
    rule_filters = extract_metadata_filters(base_query)
    if entry_plan is not None:
        merged_filters = {
            "include_expired": bool(
                entry_plan.filters.include_expired or rule_filters.get("include_expired", False)
            ),
            "channel": entry_plan.filters.channel or str(rule_filters.get("channel") or ""),
        }
    else:
        merged_filters = rule_filters

    default_sub_queries = _default_sub_queries(base_query, explicit_titles)
    plan: dict = {
        "standalone_query": base_query,
        "sub_queries": default_sub_queries,
        "query_type": query_type,
        "needs_multi_hop": needs_multi_hop,
        "entities": entities,
        "explicit_titles": explicit_titles,
        "filters": merged_filters,
        "finance_only": finance_only,
        "planner_mode": "llm"
        if (entry_plan is not None and entry_plan.mode == "llm")
        else "deterministic",
        "used_prior_context": bool(entry_plan.used_prior_context)
        if entry_plan is not None
        else False,
    }
    token_usage = empty_token_usage()
    model_calls = 0
    usage_records: list[dict] = []

    settings = taozhi_config.get_settings()
    cfg = taozhi_config.load_config()
    external_allowed = is_external_llm_allowed(job, superuser=False)
    already_rewritten = bool(entry_plan is not None and entry_plan.mode == "llm")
    should_call_planner = (
        needs_multi_hop
        if already_rewritten
        else _needs_llm_plan(base_query, entities, needs_multi_hop)
    )

    if settings.has_llm and external_allowed and should_call_planner:
        tasks = get_rag_ports().tasks
        data = get_rag_ports().data
        prior_text = ""
        digest_text = ""
        try:
            with data.connection() as conn:
                if conversation_id and refers_to_previous_question(question):
                    prev = data.conversation_question_reference(
                        conn,
                        principal.tenant_id,
                        principal.id,
                        conversation_id,
                        (job["created_at"], job["id"]),
                        None,
                    )
                    if (
                        prev
                        and prev.get("question")
                        and (prev.get("allow_external") is True)
                        and int(prev.get("input_level", 1)) < 3
                    ):
                        prior_text = str(prev["question"])
                if conversation_id:
                    memory = get_memory_system()
                    digest = memory.load_digest(conn, principal, conversation_id)
                    if digest:
                        profile = memory.token_profile(settings)
                        digest_text = memory.render_digest(
                            digest,
                            max_chars=int(
                                settings.context_conversation_digest_tokens
                                / max(profile.cjk_weight, 0.01)
                            ),
                        )
        except Exception as exc:
            telemetry.record_diagnostic("context.plan_query", "skipped", exc)

        call_id = None
        can_call = False
        try:
            with tasks.connection() as c:
                authorized_running_task(c, state, external=True)
                current = tasks.lock_running_job(c, state["job_id"], state["run_version"])
                if tasks.count_model_calls(c, state["job_id"]) < int(cfg.max_model_calls):
                    call_id = tasks.insert_model_call(
                        c, current["tenant_id"], state["job_id"], "rag.planner"
                    )
                    can_call = True
        except Exception as exc:
            telemetry.record_diagnostic("rag.planner", "skipped", exc)
            can_call = False

        if can_call:
            prompt_payload: dict = {"当前问题": redact(question)}
            if prior_text:
                prompt_payload["上一轮提问（仅用于指代消解）"] = redact(prior_text)
            if digest_text:
                prompt_payload["会话背景摘要"] = digest_text
            system, _ = RAG_PROMPTS.render("rag.query.plan", {})
            started = time.monotonic()
            outcome = "ok"
            with usage_scope() as planner_usage:
                try:
                    raw = get_rag_ports().model.chat_json(
                        [
                            {
                                "role": "user",
                                "content": json.dumps(prompt_payload, ensure_ascii=False),
                            }
                        ],
                        schema=QueryPlanOutput,
                        tier="fast",
                        system=system or "",
                        max_tokens=512,
                    )
                    parsed = QueryPlanOutput.model_validate(raw).model_dump()
                    sub_queries = [q.strip() for q in parsed["sub_queries"] if q and q.strip()][:3]
                    if len(sub_queries) == 1 and len(default_sub_queries) > 1:
                        sub_queries = [sub_queries[0], *default_sub_queries[1:]][:3]
                    if sub_queries:
                        rewritten = parsed["standalone_query"].strip() or base_query
                        refreshed_entities = list(
                            merge_unique_strings(entities, extract_entities(rewritten), limit=8)
                        )
                        refreshed_titles = list(
                            merge_unique_strings(
                                explicit_titles, extract_explicit_titles(rewritten), limit=5
                            )
                        )
                        refreshed_filters = extract_metadata_filters(rewritten)
                        plan.update(
                            standalone_query=rewritten,
                            sub_queries=sub_queries,
                            query_type=parsed["query_type"],
                            needs_multi_hop=bool(parsed["needs_multi_hop"] or len(sub_queries) > 1),
                            entities=refreshed_entities,
                            explicit_titles=refreshed_titles,
                            filters={
                                "include_expired": bool(
                                    merged_filters.get("include_expired")
                                    or refreshed_filters.get("include_expired", False)
                                ),
                                "channel": str(
                                    refreshed_filters.get("channel")
                                    or merged_filters.get("channel")
                                    or ""
                                ),
                            },
                            finance_only=_is_finance_only(rewritten),
                            planner_mode="llm",
                            used_prior_context=bool(prior_text or plan["used_prior_context"]),
                        )
                except Exception as exc:
                    outcome = "failed"
                    telemetry.record_diagnostic("rag.planner", "fallback", exc)
            elapsed = int((time.monotonic() - started) * 1000)
            usage_totals = planner_usage.to_dict()
            model_calls = 1
            token_usage = merge_token_usage(token_usage, "rag.planner", usage_totals)
            usage_records.append(
                {"role": "rag.planner", "elapsed_ms": elapsed, "outcome": outcome, **usage_totals}
            )
            if call_id:
                try:
                    with tasks.connection() as c:
                        tasks.update_model_call(
                            c,
                            call_id,
                            elapsed,
                            usage_totals["prompt_tokens"],
                            usage_totals["completion_tokens"],
                            outcome,
                        )
                except Exception as exc:
                    telemetry.record_diagnostic("storage.write", "skipped", exc)

    return {
        "question": question,
        "conversation_id": conversation_id,
        "query_plan": plan,
        "model_calls": model_calls,
        "missing": [],
        "sources": [],
        "usage": usage_records,
        "input_level": job["input_level"],
        "timing": {},
        "degraded": {},
        "token_usage": token_usage,
        "phase": RagPhase.QUERY_PLANNED.value,
    }
