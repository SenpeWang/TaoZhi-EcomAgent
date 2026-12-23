"""ChatBI 受控问数任务提交、查询与异步执行编排服务。"""

from __future__ import annotations

from typing import Any

from taozhi.application.common.task_guard import elapsed_ms, validate_task_execution
from taozhi.application.orchestration.entry_gateway import EntryRequest, resolve_entry
from taozhi.domain import telemetry
from taozhi.domain.access import can_task
from taozhi.domain.entities import Principal
from taozhi.domain.entry_gateway import BI_ROUTES, EntryPlan
from taozhi.domain.errors import Denied
from taozhi.domain.interfaces.rag import get_rag_ports


def submit_bi_query(
    store: Any,
    p: Principal,
    *,
    question: str,
    node_id: str,
    require_review: bool = False,
    idempotency_key: str | None = None,
    entry_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """提交智能问数任务（kind='bi'），由服务端强制判定输入密级上限。"""
    node = node_id or next(
        (m["node_id"] for m in p.memberships if m["role"] in ("leader", "employee")), p.root
    )
    input_level = 3 if p.superuser else (2 if p.leader else 1)
    payload: dict[str, Any] = {"require_review": bool(require_review)}
    if entry_plan is not None:
        payload["entry_plan"] = entry_plan
    with store.connection() as conn:
        job = store.job_repo.create_job(
            conn,
            p,
            "bi",
            node,
            payload,
            question,
            input_level,
            idempotency_key,
        )
        return {
            "id": job["id"],
            "task_id": job["id"],
            "state": job["state"],
            "message": "问数任务已提交",
        }


def list_bi_queries(store: Any, p: Principal) -> list[dict[str, Any]]:
    """列出当前用户有权查看的智能问数历史任务。"""
    with store.connection() as conn:
        rows = store.job_repo.list_ask_and_research_jobs(c := conn, p.tenant_id, kind="bi")
        permitted = [r for r in rows if can_task(p, r)]
        validity = store.access.batch_sources_validity(c, p, permitted)
        return [
            store.job_repo.present_job(c, p, r, False, valid_override=validity.get(r["id"], False))
            for r in permitted
            if r["owner_id"] == p.id or validity.get(r["id"], False)
        ]


def execute_bi_question(bi_store: Any, job: dict[str, Any]) -> None:
    """执行 ChatBI 受控问数工作流：经统一 EntryGateway 锁定 BI 通道后校验权限并回填终态。"""
    queue_wait_ms = elapsed_ms(job.get("created_at"), job.get("started_at"))
    execution = get_rag_ports().execution
    payload = job.get("payload") or {}
    entry_plan = EntryPlan.from_dict(payload.get("entry_plan"))
    if entry_plan is None:
        entry_plan = resolve_entry(
            EntryRequest(
                raw_query=str(job["question"]),
                allowed_routes=BI_ROUTES,
                default_route="bi",
                allow_external_llm=False,
                use_model=False,
            )
        )
    if entry_plan.mode == "refused":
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

    from taozhi.application.bi.workflow import build_bi_result, build_bi_workflow

    thread_id = f"{job['id']}:{job['run_version']}"
    initial_state = {
        "job_id": job["id"],
        "run_version": job["run_version"],
        "question": entry_plan.standalone_query,
    }
    with execution.checkpointer() as saver:
        flow = build_bi_workflow(saver, bi_store)
        with telemetry.node_span("worker.bi", "CHAIN"):
            state = flow.invoke(initial_state, {"configurable": {"thread_id": thread_id}})
            trace_id = telemetry.current_trace_id()
    validate_task_execution(state, "最终权限核验", 98)
    with execution.connection() as conn:
        row = execution.lock_running_job(conn, job["id"], job["run_version"])
        principal = execution.load_principal(conn, row["owner_id"])
        sources = state["sources"]
        if principal.version != row["owner_version"] or not execution.sources_valid(
            conn, principal, sources
        ):
            raise Denied("人员或来源权限已变化", "SOURCE_CHANGED", 409)
        result = build_bi_result(state)
        requires_review = bool((row.get("payload") or {}).get("require_review"))
        result["timing"] = {
            **(state.get("timing") or {}),
            "queue_wait_ms": queue_wait_ms,
            "e2e_ms": elapsed_ms(row.get("created_at") or job.get("created_at")),
        }
        if trace_id:
            result["trace_id"] = trace_id
        status = "review" if requires_review else "completed"
        execution.complete_job(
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
            execution.delete_checkpoint_threads(conn, [thread_id])
