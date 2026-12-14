"""企业知识库问答入口编排服务：安全拦截、语义缓存权限隔离判定与 RAG 执行。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from taozhi.application.rag.execution import execute_rag_question
from taozhi.domain.disclosure_guard import refusal_for_disclosure_request
from taozhi.domain.interfaces.rag import get_rag_ports
from taozhi.domain.question_context import recalls_previous_evidence, refers_to_previous_question


def _elapsed_ms(start_dt: datetime | None, end_dt: datetime | None = None) -> int:
    """计算两个 UTC 时间戳之间的毫秒差。"""
    if start_dt is None:
        return 0
    end_dt = end_dt if end_dt is not None else datetime.now(timezone.utc)
    return max(0, int((end_dt - start_dt).total_seconds() * 1000))


def process_question_job(job: dict[str, Any]) -> None:
    """执行企业知识库 RAG 问答前置安全拦截并交由 RAG 工作流执行。"""
    question = job["question"]
    payload = job["payload"]
    queue_wait_ms = _elapsed_ms(job.get("created_at"), job.get("started_at"))
    refusal = refusal_for_disclosure_request(question)
    if refusal:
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
                    "answer": refusal,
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
                        "e2e_ms": _elapsed_ms(row.get("created_at") or job.get("created_at")),
                    },
                },
                sources=[],
                input_level=int(job.get("input_level") or 0),
            )
        return

    cache_allowed = bool(payload.get("allow_external", True)) and not (
        recalls_previous_evidence(question, job.get("conversation_id") or "")
        or refers_to_previous_question(question)
    )
    execute_rag_question(job, allow_cache=cache_allowed, queue_wait_ms=queue_wait_ms)
