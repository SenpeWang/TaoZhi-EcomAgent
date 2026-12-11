"""企业问答入口编排服务：区分 ChatBI 受控问数与知识库 RAG 问答。"""
from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any

from taozhi.application.bi.intent import detect_data_intent, has_future_period, may_request_metric
from taozhi.application.bi.workflow import build_bi_result, build_bi_workflow
from taozhi.application.common.task_guard import validate_task_execution
from taozhi.application.rag.execution import execute_rag_question
from taozhi.domain import telemetry
from taozhi.domain.disclosure_guard import refusal_for_disclosure_request
from taozhi.domain.errors import Denied
from taozhi.domain.interfaces.ports import get_bi_store, get_services_store
from taozhi.domain.question_context import (
    recalls_previous_evidence,
    refers_to_previous_question,
    requested_business_resources,
)


def _elapsed_ms(start_dt: datetime | None, end_dt: datetime | None = None) -> int:
    """计算两个 UTC 时间戳之间的毫秒差。"""
    if start_dt is None:
        return 0
    end_dt = end_dt if end_dt is not None else datetime.now(timezone.utc)
    return max(0, int((end_dt - start_dt).total_seconds() * 1000))


def _execute_bi_question(
    job: dict[str, Any],
    data_intent: dict[str, Any],
    *,
    queue_wait_ms: int,
) -> None:
    """执行 ChatBI 受控问数工作流并校验权限后回填任务终态。"""
    bi_store = get_bi_store()
    services = get_services_store()
    thread_id = f"{job['id']}:{job['run_version']}"
    initial_state = {
        "job_id": job["id"],
        "run_version": job["run_version"],
        "data_intent": data_intent,
    }
    with services.checkpointer() as saver:
        flow = build_bi_workflow(saver, bi_store)
        with telemetry.node_span("worker.bi", "CHAIN"):
            state = flow.invoke(initial_state, {"configurable": {"thread_id": thread_id}})
            trace_id = telemetry.current_trace_id()
    validate_task_execution(state, "最终权限核验", 98)
    with bi_store.connection() as conn:
        row = bi_store.job_repo.lock_running_job(conn, job["id"], job["run_version"])
        principal = bi_store.access.load_principal(conn, row["owner_id"])
        sources = state["sources"]
        if principal.version != row["owner_version"] or not bi_store.access.sources_valid(conn, principal, sources):
            raise Denied("人员或来源权限已变化", "SOURCE_CHANGED", 409)
        result = build_bi_result(state)
        requires_review = bool((row.get("payload") or {}).get("require_review"))
        result["timing"] = {
            **(state.get("timing") or {}),
            "queue_wait_ms": queue_wait_ms,
            "e2e_ms": _elapsed_ms(row.get("created_at") or job.get("created_at")),
        }
        if trace_id:
            result["trace_id"] = trace_id
        status = "review" if requires_review else "completed"
        bi_store.job_repo.complete_job(
            conn,
            tenant_id=principal.tenant_id,
            job_id=job["id"],
            run_version=job["run_version"],
            state=status,
            stage="等待业务负责人审核" if requires_review else "已完成",
            result=result,
            sources=sources,
            input_level=state["input_level"],
        )
        if status == "completed":
            bi_store.job_repo.delete_checkpoint_threads(conn, [thread_id])


def process_question_job(job: dict[str, Any]) -> None:
    """按提问语义分发至安全拒绝、ChatBI 受控问数或企业知识库 RAG 问答。"""
    question = job["question"]
    payload = job["payload"]
    queue_wait_ms = _elapsed_ms(job.get("created_at"), job.get("started_at"))
    refusal = refusal_for_disclosure_request(question)
    if refusal:
        services = get_services_store()
        with services.connection() as conn:
            row = services.job_repo.lock_running_job(conn, job["id"], job["run_version"])
            principal = services.access.load_principal(conn, row["owner_id"])
            services.job_repo.complete_job(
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

    business = requested_business_resources(question, payload)
    explicit_doc = bool(re.search(r"《[^》]+》", question))
    cache_allowed = payload.get("allow_external", True) and not (
        business
        or recalls_previous_evidence(question, job.get("conversation_id") or "")
        or refers_to_previous_question(question)
    )
    data_intent: dict[str, Any] | None = None
    if not business and not explicit_doc and not has_future_period(question) and may_request_metric(question):
        try:
            bi_store = get_bi_store()
            with bi_store.connection() as conn:
                principal = bi_store.access.load_principal(conn, job["owner_id"])
                data_intent = detect_data_intent(bi_store, conn, principal, question)
        except Exception as exc:
            cache_allowed = False
            telemetry.record_diagnostic("workflow.intent", "fallback", exc)

    if data_intent:
        _execute_bi_question(job, data_intent, queue_wait_ms=queue_wait_ms)
        return
    execute_rag_question(job, allow_cache=cache_allowed, queue_wait_ms=queue_wait_ms)
