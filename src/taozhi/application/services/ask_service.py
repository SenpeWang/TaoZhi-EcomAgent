"""企业知识库问答入口编排服务：统一经 EntryGateway 解析并交由 RAG 工作流执行。"""

from __future__ import annotations

from typing import Any

from taozhi import config as taozhi_config
from taozhi.application.common.task_guard import elapsed_ms
from taozhi.application.orchestration.entry_gateway import EntryRequest, resolve_entry
from taozhi.application.rag.execution import execute_rag_question
from taozhi.application.rag.phases import is_external_llm_allowed
from taozhi.domain import telemetry
from taozhi.domain.entry_gateway import RAG_ROUTES, EntryPlan
from taozhi.domain.interfaces.memory import get_memory_system
from taozhi.domain.interfaces.rag import get_rag_ports
from taozhi.domain.question_context import recalls_previous_evidence, refers_to_previous_question


def _load_rag_prior_context(
    job: dict[str, Any],
    *,
    question: str,
    allow_external_llm: bool,
) -> tuple[str, str]:
    """按外发与密级策略加载上一轮提问与会话摘要，供 L2 指代消解使用。"""
    conversation_id = str(job.get("conversation_id") or "")
    if not conversation_id or not allow_external_llm or not refers_to_previous_question(question):
        return "", ""
    prior_text = ""
    digest_text = ""
    ports = get_rag_ports()
    settings = taozhi_config.get_settings()
    try:
        with ports.data.connection() as conn:
            principal = ports.execution.load_principal(conn, job["owner_id"])
            prev = ports.data.conversation_question_reference(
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
            memory = get_memory_system()
            digest = memory.load_digest(conn, principal, conversation_id)
            if digest:
                profile = memory.token_profile(settings)
                digest_text = memory.render_digest(
                    digest,
                    max_chars=int(
                        settings.context_conversation_digest_tokens / max(profile.cjk_weight, 0.01)
                    ),
                )
    except Exception as exc:
        telemetry.record_diagnostic("context.ask_entry", "skipped", exc)
    return prior_text, digest_text


def _resolve_ask_entry_plan(job: dict[str, Any]) -> EntryPlan:
    """复用透传的 EntryPlan，或经统一 EntryGateway 锁定 RAG 通道完成 L0-L3 解析。"""
    payload = job.get("payload") or {}
    precomputed = EntryPlan.from_dict(payload.get("entry_plan"))
    if precomputed is not None:
        return precomputed
    question = str(job["question"])
    settings = taozhi_config.get_settings()
    allow_external_llm = is_external_llm_allowed(job, superuser=False)
    prior_text, digest_text = _load_rag_prior_context(
        job,
        question=question,
        allow_external_llm=allow_external_llm,
    )
    return resolve_entry(
        EntryRequest(
            raw_query=question,
            allowed_routes=RAG_ROUTES,
            default_route="rag",
            prior_question=prior_text,
            conversation_digest=digest_text,
            allow_external_llm=allow_external_llm,
            use_model=bool(settings.has_llm),
        )
    )


def process_question_job(job: dict[str, Any]) -> None:
    """经统一 EntryGateway 完成安全拦截与指代改写后，交由 RAG 工作流执行。"""
    question = job["question"]
    payload = job["payload"]
    queue_wait_ms = elapsed_ms(job.get("created_at"), job.get("started_at"))
    entry_plan = _resolve_ask_entry_plan(job)
    if entry_plan.mode == "refused":
        execution = get_rag_ports().execution
        with execution.connection() as conn:
            row = execution.lock_running_job(conn, job["id"], job["run_version"])
            principal = execution.load_principal(conn, row["owner_id"])
            execution.complete_job(
                conn,
                tenant_id=principal.tenant_id,
                job_id=job["id"],
                run_version=job["run_version"],
                state="completed",
                stage="已触发安全拒绝",
                result={
                    "answer": entry_plan.refusal_message,
                    "answer_basis": "insufficient_evidence",
                    "public_sources": [],
                    "guidance": "该请求涉及越权获取受限原文或内部凭据，系统已拒绝。",
                    "citations": [],
                    "specialists": [],
                    "missing": [],
                    "hard_block": True,
                    "external_blocked": False,
                    "model_calls": 0,
                    "usage": [],
                    "timing": {
                        "queue_wait_ms": queue_wait_ms,
                        "e2e_ms": elapsed_ms(row.get("created_at") or job.get("created_at")),
                    },
                },
                sources=[],
                input_level=int(job.get("input_level") or 0),
            )
        return

    resolved_followup = bool(entry_plan.mode == "llm")
    cache_allowed = bool(payload.get("allow_external", True)) and (
        resolved_followup
        or not (
            recalls_previous_evidence(question, job.get("conversation_id") or "")
            or refers_to_previous_question(question)
        )
    )
    execute_rag_question(
        job,
        allow_cache=cache_allowed,
        queue_wait_ms=queue_wait_ms,
        entry_plan=entry_plan,
    )
