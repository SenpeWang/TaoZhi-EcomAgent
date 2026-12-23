"""运行企业知识库问答工作流并校验语义缓存、会话摘要与发布权限。"""

from __future__ import annotations

import hashlib
from typing import Any

from taozhi.application.common.task_guard import (
    authorized_running_task,
    elapsed_ms,
    empty_token_usage,
    validate_task_execution,
)
from taozhi.application.rag.phases import RAG_GRAPH_VERSION, is_external_llm_allowed
from taozhi.application.rag.workflow import build_rag_workflow
from taozhi.config import get_settings
from taozhi.domain import telemetry
from taozhi.domain.errors import Denied
from taozhi.domain.interfaces.memory import get_memory_system
from taozhi.domain.interfaces.rag import get_rag_ports
from taozhi.domain.memory import merge_digest
from taozhi.domain.question_context import recalls_previous_evidence, refers_to_previous_question


def _remember_digest(conn: Any, principal: Any, job: dict[str, Any], state: dict[str, Any]) -> None:
    """把本轮已核验引用要点合并进会话摘要；失败只记诊断，不影响作答结果。"""
    if not job.get("conversation_id"):
        return
    try:
        settings = get_settings()
        memory = get_memory_system()
        conversation_id = str(job["conversation_id"])
        existing = memory.load_digest(conn, principal, conversation_id) or {}
        evidence = state.get("evidence") or []
        used = state.get("used_indices") or []
        raw_claims = [
            {"evidence_index": idx, "claim": str((evidence[idx] or {}).get("quote") or "")[:200]}
            for idx in used
            if isinstance(idx, int) and 0 <= idx < len(evidence)
        ]
        claims = memory.digest_claims(raw_claims, evidence)
        if not claims:
            return
        profile = memory.token_profile(settings)
        goal_cap = int(settings.context_conversation_digest_tokens / max(profile.cjk_weight, 0.01))
        digest = merge_digest(
            existing,
            new_claims=claims,
            source_documents=[
                str(item.get("document_id") or "")
                for item in (state.get("sources") or [])
                if item.get("document_id")
            ],
            max_chars=goal_cap,
        )
        if not digest.get("goal"):
            digest["goal"] = str(state.get("question") or "")[:goal_cap]
        covered = sorted(
            {str(job["id"])} | {str(item) for item in (existing.get("covered_job_ids") or [])}
        )
        digest["covered_job_ids"] = covered
        memory.save_digest(conn, principal, conversation_id, digest, covered)
    except Exception as exc:
        telemetry.record_diagnostic("storage.memory", "skipped", exc)


def _principal_scope_hash(principal: Any) -> str:
    """为主体生成稳定的权限域签名（租户、老板权限、职级与节点角色），防止跨权限域共享缓存。"""
    nodes_raw = getattr(principal, "nodes", None) or {}
    node_items = sorted(
        (str(k), str((v or {}).get("role") if isinstance(v, dict) else v))
        for k, v in nodes_raw.items()
    )
    raw = (
        f"{getattr(principal, 'tenant_id', '')}|"
        f"{bool(getattr(principal, 'superuser', False))}|"
        f"{getattr(principal, 'role_level', '')}|"
        f"{node_items}"
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _try_answer_from_semantic_cache(
    job: dict[str, Any],
    cache: Any,
    queue_wait_ms: int,
    acl_scope_hash: str,
    *,
    cache_query: str = "",
) -> bool:
    """检索语义缓存并在来源权限实时有效时直接回填问答终态（按条精准驱逐脏缓存）。"""
    lookup_query = cache_query.strip() or job["question"]
    ports = get_rag_ports().execution
    with telemetry.node_span("knowledge.cache_lookup", "CHAIN"):
        with ports.connection() as c:
            p = ports.load_principal(c, job["owner_id"])
            epoch = ports.tenant_epoch(c, job["tenant_id"])
        cached = None
        excluded: set[str] = set()
        for _ in range(5):
            cand = cache.get(
                job["tenant_id"],
                lookup_query,
                input_level=job["input_level"],
                boss=p.superuser,
                epoch=epoch,
                acl_scope_hash=acl_scope_hash,
                exclude_ids=excluded,
            )
            if not cand:
                break
            if cand.get("sources"):
                with ports.connection() as c:
                    if ports.sources_valid(c, p, cand.get("sources", [])):
                        cached = cand
                        break
            if cand.get("entry_id"):
                entry_id = str(cand["entry_id"])
                excluded.add(entry_id)
                cache.invalidate(job["tenant_id"], entry_id=entry_id)
    if not cached:
        return False

    with (
        telemetry.node_span("worker.semantic_cache_hit", "CHAIN"),
        get_rag_ports().execution.connection() as c,
    ):
        p, row = authorized_running_task(
            c,
            {"job_id": job["id"], "run_version": job["run_version"], "sources": cached["sources"]},
            external=False,
        )
        if get_rag_ports().execution.tenant_epoch(
            c, p.tenant_id
        ) != epoch or not get_rag_ports().execution.sources_valid(c, p, cached["sources"]):
            return False
        e2e_ms = elapsed_ms(job.get("created_at"))
        result = {
            "answer": cached["answer"],
            "answer_basis": "internal_evidence",
            "public_sources": [],
            "guidance": "",
            "citations": cached["citations"],
            "specialists": [{"name": "semantic_cache", "count": 1}],
            "missing": [],
            "hard_block": False,
            "external_blocked": False,
            "model_calls": 0,
            "usage": [
                {"role": "semantic_cache", "elapsed_ms": cached["latency_ms"], "outcome": "hit"}
            ],
            "cache_hit": True,
            "similarity": cached["similarity"],
            "timing": {
                "queue_wait_ms": queue_wait_ms,
                "cache_lookup_ms": cached["latency_ms"],
                "e2e_ms": e2e_ms,
            },
            "token_usage": empty_token_usage(),
            "degraded": {},
        }
        trace_id = telemetry.current_trace_id()
        if trace_id:
            result["trace_id"] = trace_id
        get_rag_ports().execution.complete_job(
            c,
            tenant_id=p.tenant_id,
            job_id=job["id"],
            run_version=job["run_version"],
            state="review" if row["payload"].get("require_review") else "completed",
            stage="等待业务负责人审核"
            if row["payload"].get("require_review")
            else "已完成（命中语义缓存）",
            result=result,
            sources=cached["sources"],
            input_level=job["input_level"],
        )
        if job.get("conversation_id") and not row["payload"].get("require_review"):
            cited_indices = [
                idx for idx, cit in enumerate(cached.get("citations") or []) if cit.get("cited")
            ]
            _remember_digest(
                c,
                p,
                job,
                {
                    "question": job["question"],
                    "used_indices": cited_indices,
                    "evidence": cached.get("citations") or [],
                    "sources": cached["sources"],
                },
            )
        return True


def _build_question_result(state: dict[str, Any]) -> dict[str, Any]:
    """将 RAG v4 工作流终态裁剪组装为前端与报告可消费的结果负载。"""
    citation_fields = ("document_id", "version", "title", "quote", "page", "chunk_id", "mime_type")
    used = set(state.get("used_indices") or ())
    used.update(state.get("excerpt_indices") or ())
    generator_summary = (
        [{"name": "rag.generator", "count": len(used)}]
        if used and state.get("answer_basis") == "internal_evidence"
        else []
    )
    return {
        "answer": state["answer"],
        "answer_basis": state["answer_basis"],
        "public_sources": state.get("public_sources") or [],
        "guidance": state.get("guidance") or "",
        "citations": [
            {**{field: item.get(field, "") for field in citation_fields}, "cited": index in used}
            for index, item in enumerate(state.get("evidence") or [])
        ],
        "specialists": generator_summary,
        "missing": state.get("missing") or [],
        "hard_block": bool(state.get("hard_block")),
        "external_blocked": bool(state.get("external_blocked")),
        "model_calls": int(state.get("model_calls") or 0),
        "usage": state.get("usage") or [],
        "cache_hit": False,
        "token_usage": state.get("token_usage") or empty_token_usage(),
        "degraded": state.get("degraded") or {},
    }


def execute_rag_question(
    job: dict[str, Any],
    *,
    allow_cache: bool,
    queue_wait_ms: int,
    entry_plan: Any = None,
) -> None:
    """执行知识库 RAG v4 受控问答工作流，启用 single-flight 合并与权限隔离语义缓存。"""
    conversation_id = str(job.get("conversation_id") or "")
    resolved_plan = entry_plan
    cache_query = (
        resolved_plan.standalone_query
        if resolved_plan is not None and getattr(resolved_plan, "standalone_query", "")
        else job["question"]
    )
    resolved_followup = bool(
        resolved_plan is not None and getattr(resolved_plan, "mode", "") == "llm"
    )
    is_followup = bool(
        not resolved_followup
        and conversation_id
        and (
            refers_to_previous_question(job["question"])
            or recalls_previous_evidence(job["question"], conversation_id)
        )
    )
    cache = (
        get_rag_ports().execution.semantic_cache() if (allow_cache and not is_followup) else None
    )
    acl_scope_hash = ""
    inflight_key = ""
    inflight_evt = None
    is_leader = True
    if cache is not None:
        with get_rag_ports().execution.connection() as scope_conn:
            p_scope = get_rag_ports().execution.load_principal(scope_conn, job["owner_id"])
        acl_scope_hash = _principal_scope_hash(p_scope)
        input_level = int(job.get("input_level", 1))
        allow_external = is_external_llm_allowed(
            job, superuser=bool(getattr(p_scope, "superuser", False))
        )
        if _try_answer_from_semantic_cache(
            job, cache, queue_wait_ms, acl_scope_hash, cache_query=cache_query
        ):
            return
        acquire_fn = getattr(cache, "acquire_inflight", None)
        if callable(acquire_fn):
            inflight_key, inflight_evt, is_leader = acquire_fn(
                job["tenant_id"],
                acl_scope_hash,
                cache_query,
                input_level=input_level,
                allow_external=allow_external,
            )
            if not is_leader:
                inflight_evt.wait(timeout=30.0)
                if _try_answer_from_semantic_cache(
                    job, cache, queue_wait_ms, acl_scope_hash, cache_query=cache_query
                ):
                    return
                inflight_key, inflight_evt, is_leader = acquire_fn(
                    job["tenant_id"],
                    acl_scope_hash,
                    cache_query,
                    input_level=input_level,
                    allow_external=allow_external,
                )

    try:
        thread_id = f"{job['id']}:{job['run_version']}:{RAG_GRAPH_VERSION}"
        initial_state: dict[str, Any] = {"job_id": job["id"], "run_version": job["run_version"]}
        if resolved_plan is not None:
            initial_state["entry_plan"] = resolved_plan.to_dict()
        with get_rag_ports().execution.checkpointer() as saver:
            flow = build_rag_workflow(saver)
            with telemetry.node_span("worker.question", "CHAIN"):
                state = flow.invoke(initial_state, {"configurable": {"thread_id": thread_id}})
                trace_id = telemetry.current_trace_id()
        validate_task_execution(state, "最终权限核验", 98)
        with get_rag_ports().execution.connection() as c:
            row = get_rag_ports().execution.lock_running_job(c, job["id"], job["run_version"])
            p = get_rag_ports().execution.load_principal(c, row["owner_id"])
            sources = state["sources"]
            if p.version != row["owner_version"] or not get_rag_ports().execution.sources_valid(
                c, p, sources
            ):
                raise Denied("人员或来源权限已变化", "SOURCE_CHANGED", 409)
            result = _build_question_result(state)
            requires_review = state["review"]
            result["timing"] = {
                **(state.get("timing") or {}),
                "queue_wait_ms": queue_wait_ms,
                "e2e_ms": elapsed_ms(row.get("created_at") or job.get("created_at")),
            }
            if trace_id:
                result["trace_id"] = trace_id
            status = "review" if requires_review else "completed"
            get_rag_ports().execution.complete_job(
                c,
                tenant_id=p.tenant_id,
                job_id=job["id"],
                run_version=job["run_version"],
                state=status,
                stage="等待业务负责人审核" if requires_review else "已完成",
                result=result,
                sources=sources,
                input_level=state["input_level"],
            )
            if cache is not None:
                epoch = get_rag_ports().execution.tenant_epoch(c, p.tenant_id)
            if status == "completed":
                get_rag_ports().execution.delete_checkpoint_threads(c, [thread_id])

        if status == "completed" and job.get("conversation_id"):
            try:
                with get_rag_ports().execution.connection() as digest_conn:
                    _remember_digest(digest_conn, p, job, state)
            except Exception as exc:
                telemetry.record_diagnostic("storage.memory", "skipped", exc)

        if (
            cache is not None
            and status == "completed"
            and state.get("answer_basis") == "internal_evidence"
            and state.get("used_indices")
            and not state.get("missing")
        ):
            try:
                cache.put(
                    job["tenant_id"],
                    cache_query,
                    state["answer"],
                    result["citations"],
                    sources,
                    state.get("input_level", job["input_level"]),
                    redacted=not p.superuser,
                    epoch=epoch,
                    acl_scope_hash=acl_scope_hash,
                )
            except Exception as exc:
                telemetry.record_diagnostic("storage.write", "skipped", exc)
    finally:
        if cache is not None and inflight_evt is not None and is_leader:
            release_fn = getattr(cache, "release_inflight", None)
            if callable(release_fn):
                release_fn(inflight_key, inflight_evt)
