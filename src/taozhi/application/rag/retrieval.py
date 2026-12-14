"""企业知识问答多子查询混合检索、自适应缺口补查（CRAG）与权限门禁节点。"""

from __future__ import annotations

from taozhi.application.common.task_guard import merge_token_usage, validate_task_execution
from taozhi.application.orchestration.controller import detect_rewrite_deadlock
from taozhi.config import load_config
from taozhi.domain import telemetry
from taozhi.domain.entities import Principal
from taozhi.domain.interfaces.memory import get_conversation_memory
from taozhi.domain.interfaces.rag import get_rag_ports
from taozhi.domain.question_context import extract_search_keyword, refers_to_previous_question
from taozhi.domain.rag_verification import RetrievalDecision, is_finance_evidence
from taozhi.domain.ranking import fuse_evidence_rounds
from taozhi.domain.text_guard import detect_injection

from .phases import RagPhase, is_external_llm_allowed
from .query_expansion import build_hyde_vector
from .state import State

_EVIDENCE_LIMIT = 10


def _has_model_budget(conn, job_id: str, max_calls: int) -> bool:
    """检查当前任务是否仍有剩余模型调用预算。"""
    return get_rag_ports().tasks.count_model_calls(conn, job_id) < int(max_calls)


def _run_hyde(
    query: str,
    *,
    tenant_id: str,
    job_id: str,
    max_model_calls: int,
    allowed: bool,
    trace_out: dict,
) -> object | None:
    """在释放数据库连接后检查模型预算并执行 HyDE 向量扩展，同时记录任务调用账本。"""
    if not allowed:
        return None
    tasks = getattr(get_rag_ports(), "tasks", None)
    has_budget = True
    if tasks is not None:
        with tasks.connection() as tc:
            has_budget = _has_model_budget(tc, job_id, max_model_calls)
    vector = build_hyde_vector(
        query,
        ports=get_rag_ports(),
        allowed=has_budget,
        trace_out=trace_out,
    )
    if (
        tasks is not None
        and tenant_id
        and (trace_out.get("llm_attempts") or trace_out.get("llm_errors"))
    ):
        try:
            with tasks.connection() as tc:
                call_id = tasks.insert_model_call(tc, tenant_id, job_id, "rag.hyde")
                if call_id:
                    tasks.update_model_call(
                        tc,
                        call_id,
                        int(trace_out.get("elapsed_ms") or 0),
                        int(trace_out.get("prompt_tokens") or 0),
                        int(trace_out.get("completion_tokens") or 0),
                        str(trace_out.get("outcome") or "ok"),
                    )
        except Exception as exc:
            telemetry.record_diagnostic("storage.write", "skipped", exc)
    return vector


def _query_context(
    conn, p: Principal, job: dict, state: State, retry: bool
) -> tuple[str, str | None, bool]:
    """按外发授权检查是否需要用上一轮问题补全检索词，且不把前问写入检查点。"""
    plan = state.get("query_plan") or {}
    base_query = str(plan.get("standalone_query") or state["question"])
    if plan.get("planner_mode") == "llm" and plan.get("used_prior_context") and not retry:
        return base_query, None, True
    reference_id = state.get("prior_question_id")
    if not refers_to_previous_question(state["question"]) or (retry and reference_id is None):
        return base_query, None, True
    previous = get_rag_ports().data.conversation_question_reference(
        conn,
        p.tenant_id,
        p.id,
        job.get("conversation_id") or "",
        (job["created_at"], job["id"]),
        reference_id if retry else None,
    )
    if not previous or not previous["question"] or previous["question"] == base_query:
        return base_query, None, True
    can_use_hyde = previous["allow_external"] is True and previous["input_level"] < 3
    return f"{previous['question']} {base_query}", previous["id"], can_use_hyde


def _collect_documents(
    conn,
    principal: Principal,
    queries: list[str],
    preferred_titles: list[str],
    hyde_vector,
    search_trace: dict,
    metadata_filters: dict | None = None,
) -> list[dict]:
    """按单/多子查询检索授权文档，前置下推时效渠道过滤并拦截注入片段。"""
    data = get_rag_ports().data
    cleaned = [q.strip() for q in queries if q and q.strip()]
    if len(cleaned) <= 1:
        candidates = data.search_documents(
            conn,
            principal,
            cleaned[0] if cleaned else "",
            _EVIDENCE_LIMIT,
            hyde_vector=hyde_vector,
            trace_out=search_trace,
            preferred_titles=preferred_titles or None,
            metadata_filters=metadata_filters,
        )
    else:
        candidates = data.search_documents_multi(
            conn,
            principal,
            cleaned,
            _EVIDENCE_LIMIT,
            preferred_titles=preferred_titles or None,
            hyde_vector=hyde_vector,
            trace_out=search_trace,
            metadata_filters=metadata_filters,
        )
    return [doc for doc in candidates if not detect_injection(doc["quote"])[0]]


def _missing_entities(entities: list[str], evidence: list[dict]) -> list[str]:
    """检测多实体对比提问中在当前召回证据里零命中的实体。"""
    if len(entities) < 2 or not evidence:
        return []
    haystack = "\n".join(
        f"{doc.get('title', '')}\n{doc.get('quote', '')}" for doc in evidence
    ).upper()
    return [ent for ent in entities if ent.upper() not in haystack]


def _document_sources(evidence: list[dict]) -> list[dict]:
    """从证据列表中提取可追溯的来源标识字段。"""
    fields = ("kind", "document_id", "version", "acl_version", "tenant_id")
    return [{key: doc[key] for key in fields} for doc in evidence]


def _retrieval_metrics(state: State, search: dict, hyde: dict, retry: bool) -> dict:
    """累加检索耗时、模型调用账本与降级标记，供图状态增量写回。"""
    timing = state.get("timing", {})
    totals = {
        k: timing.get(k, 0) + search.get(k, 0)
        for k in ("embed_ms", "es_ms", "pg_ann_ms", "rerank_ms")
    }
    totals["pg_ann_ms"] += search.get("hyde_ann_ms", 0)
    totals["hyde_ms"] = timing.get("hyde_ms", 0) + hyde.get("elapsed_ms", 0)
    degraded = dict(state.get("degraded", {}))
    for key in ("es_fallback", "rerank_fallback", "ann_blocked"):
        degraded[key] = bool(degraded.get(key) or search.get(key))
    degraded["hyde_used"] = bool(degraded.get("hyde_used") or hyde.get("used"))
    degraded["adaptive_retry"] = retry
    update: dict = {"timing": totals, "degraded": degraded}
    if hyde.get("llm_attempts") or hyde.get("llm_errors"):
        usage_fields = (
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "cost_usd",
            "llm_attempts",
            "llm_errors",
            "failovers",
        )
        record = {
            "role": "rag.hyde",
            "elapsed_ms": int(hyde.get("elapsed_ms") or 0),
            "outcome": str(hyde.get("outcome") or "ok"),
            **{key: hyde[key] for key in usage_fields if key in hyde},
        }
        update["model_calls"] = int(state.get("model_calls") or 0) + 1
        update["usage"] = [*(state.get("usage") or []), record]
        update["token_usage"] = merge_token_usage(state.get("token_usage"), "hyde", hyde)
    return update


def _gate_context(state: State, principal: Principal, job: dict, evidence: list[dict]) -> dict:
    """召回多轮会话证据与摘要，校验权限/外发许可并输出下游门禁决策。"""
    question = state["question"]
    plan = state.get("query_plan") or {}
    with get_rag_ports().data.connection() as conn:
        with telemetry.node_span("rag.retrieve.gate", "CHAIN"):
            with telemetry.node_span("context.recall_conversation", "CHAIN") as span:
                recalled, recalled_sources = get_conversation_memory().get_followup_context(
                    conn,
                    principal,
                    question,
                    job["input_level"],
                    job.get("conversation_id") or "",
                    before=(job["created_at"], job["id"]),
                )
                if span is not None:
                    span.set_attribute("context.evidence_count", len(recalled))
            digest: dict = {}
            if job.get("conversation_id"):
                try:
                    digest = (
                        get_conversation_memory().load_digest(
                            conn, principal, str(job["conversation_id"])
                        )
                        or {}
                    )
                except Exception as exc:
                    telemetry.record_diagnostic("storage.memory", "skipped", exc)
        if recalled:
            seen = {doc["chunk_id"] for doc in evidence}
            extra = [
                doc
                for doc in recalled
                if doc["chunk_id"] not in seen and not detect_injection(doc["quote"])[0]
            ]
            evidence = (evidence + extra)[:_EVIDENCE_LIMIT]

        sources = _document_sources(evidence)
        prior_sources = [source for source in recalled_sources if source not in sources]
        sources.extend(prior_sources)
        blocked = (
            not is_external_llm_allowed(job, superuser=bool(getattr(principal, "superuser", False)))
            or any(not doc["ai_allowed"] for doc in evidence)
            or (
                bool(prior_sources)
                and not get_rag_ports().data.sources_valid(
                    conn, principal, prior_sources, external=True
                )
            )
        )

    hard_block = not evidence
    decision: RetrievalDecision = "generate_answer"
    if plan.get("finance_only") and not any(is_finance_evidence(doc) for doc in evidence):
        decision, hard_block = "no_finance_evidence", True
    elif hard_block:
        decision = "no_authorized_evidence"
    elif blocked:
        decision = "external_processing_blocked"

    update: dict = {
        "evidence": evidence,
        "sources": sources,
        "hard_block": hard_block,
        "external_blocked": blocked,
        "retrieval_decision": decision,
        "has_recalled_context": bool(recalled or recalled_sources),
        "conversation_digest": digest,
        "degraded": {
            **state["degraded"],
            "ann_blocked": not evidence and state["degraded"]["ann_blocked"],
        },
    }
    if hard_block or blocked:
        if decision == "no_finance_evidence":
            message = "缺少已授权的财务或经营分析资料，不能推测经营数据"
        elif blocked:
            message = "当前资料未获外部 AI 处理许可，无法自动核验。"
        else:
            message = "缺少可靠资料，无法给出事实结论。"
        update.update(
            missing=[message], review=bool(job["payload"].get("require_review") and not hard_block)
        )
    return update


def retrieve_evidence(state: State) -> dict:
    """多子查询混合检索、自适应缺口定向补查（CRAG）与权限门禁节点。"""
    principal, job = validate_task_execution(state, "检索授权资料", 28)
    cfg = load_config()
    plan = state.get("query_plan") or {}
    preferred_titles = list(plan.get("explicit_titles") or [])
    metadata_filters = plan.get("filters") or None
    sub_queries = list(plan.get("sub_queries") or [state["question"]])
    entities = list(plan.get("entities") or [])

    external_allowed = is_external_llm_allowed(
        job, superuser=bool(getattr(principal, "superuser", False))
    )
    search, hyde = {}, {}
    with get_rag_ports().data.connection() as conn:
        query, prior_id, can_use_hyde = _query_context(conn, principal, job, state, retry=False)
    effective_queries = sub_queries if len(sub_queries) > 1 else [query]
    vector = None
    if not cfg.adaptive_hyde and can_use_hyde:
        vector = _run_hyde(
            query,
            tenant_id=str(getattr(principal, "tenant_id", "") or ""),
            job_id=state["job_id"],
            max_model_calls=cfg.max_model_calls,
            allowed=external_allowed,
            trace_out=hyde,
        )
    with get_rag_ports().data.connection() as conn:
        evidence = _collect_documents(
            conn,
            principal,
            effective_queries,
            preferred_titles,
            vector,
            search,
            metadata_filters=metadata_filters,
        )

    sufficient = any(doc.get("score", 0) >= 0.05 for doc in evidence)
    missing_ents = _missing_entities(entities, evidence)
    top_score = max(
        (doc["rerank_score"] for doc in evidence if doc.get("rerank_score") is not None),
        default=None,
    )
    gap_decision: RetrievalDecision = "sufficient_evidence"
    if not sufficient:
        gap_decision = "retry_weak_evidence"
    elif missing_ents:
        gap_decision = "retry_missing_entity"
    elif cfg.adaptive_hyde and top_score is not None and top_score < cfg.hyde_rerank_threshold:
        gap_decision = "retry_low_confidence"

    metrics = _retrieval_metrics(state, search, hyde, retry=False)
    search_count = 1
    retry_reason = ""
    did_retry = False
    if gap_decision in {"retry_weak_evidence", "retry_missing_entity", "retry_low_confidence"}:
        retry_reason = gap_decision
        principal, job = validate_task_execution(state, "补充检索授权资料", 38)
        search, hyde = {}, {}
        with telemetry.node_span("rag.retrieve.refine", "CHAIN"):
            with get_rag_ports().data.connection() as conn:
                base_q, _, can_use_hyde = _query_context(
                    conn,
                    principal,
                    job,
                    {**state, "prior_question_id": prior_id},
                    retry=True,
                )
            target_q = (
                f"{' '.join(missing_ents)} {extract_search_keyword(base_q)}".strip()
                if missing_ents
                else base_q
            )
            vector = None
            if cfg.adaptive_hyde and can_use_hyde:
                vector = _run_hyde(
                    target_q,
                    tenant_id=str(getattr(principal, "tenant_id", "") or ""),
                    job_id=state["job_id"],
                    max_model_calls=cfg.max_model_calls,
                    allowed=external_allowed,
                    trace_out=hyde,
                )
            candidate = target_q if missing_ents else extract_search_keyword(base_q)
            rewrite = base_q
            if candidate and not detect_rewrite_deadlock(candidate, [base_q, state["question"]]):
                rewrite = candidate
            if rewrite != base_q or vector is not None:
                did_retry = True
                with get_rag_ports().data.connection() as conn:
                    supplement = _collect_documents(
                        conn,
                        principal,
                        [rewrite],
                        preferred_titles,
                        vector,
                        search,
                        metadata_filters=metadata_filters,
                    )
                search_count += 1
                evidence = fuse_evidence_rounds(evidence, supplement, _EVIDENCE_LIMIT)
        metrics = {
            **metrics,
            **_retrieval_metrics({**state, **metrics}, search, hyde, retry=did_retry),
        }

    gate = _gate_context({**state, **metrics}, principal, job, evidence)
    return {
        **metrics,
        **gate,
        "prior_question_id": prior_id,
        "retrieval_search_count": search_count,
        "retrieval_retry_reason": retry_reason,
        "phase": RagPhase.EVIDENCE_READY.value,
    }
