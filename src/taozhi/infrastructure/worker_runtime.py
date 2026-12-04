"""Worker 运行期适配器：数据库、任务队列与追踪的通用绑定。"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from taozhi.infrastructure import task_queue
from taozhi.infrastructure.observability.span_writer import flush_spans
from taozhi.infrastructure.observability.tracing import job_trace, record_diagnostic, setup_tracing
from taozhi.infrastructure.persistence import document_repo, job_repo
from taozhi.infrastructure.persistence.database import close_pools, database_connection


def _renew_lease(job: dict, worker_id: str, lease_seconds: int) -> None:
    """续约任务租约。"""
    with database_connection() as conn:
        job_repo.renew_lease_once(conn, job["id"], job["run_version"], worker_id, lease_seconds)


def _heartbeat(worker_id: str) -> None:
    """上报 Worker 心跳。"""
    with database_connection() as conn:
        job_repo.touch_worker_heartbeat(conn, worker_id, prune=True)


def _fail_job(job: dict, status: str, message: str) -> None:
    """在单一事务内锁定任务并写入失败/取消终态。"""
    with database_connection() as conn:
        row = job_repo.get_job_by_id(conn, job["id"], for_update=True)
        if not row or row["state"] != "running" or row["run_version"] != job["run_version"]:
            return
        job_repo.mark_job_failed_or_cancelled(conn, job, status, message)
        if job["kind"] == "ingest":
            document_repo.mark_document_ingest_failed(
                conn, job["payload"]["document_id"], job["payload"]["version"], message)


def build_worker_runtime() -> Any:
    """构造 Worker 运行期绑定。"""
    return SimpleNamespace(
        connection=database_connection,
        renew_lease=_renew_lease,
        heartbeat=_heartbeat,
        fail_job=_fail_job,
        claim_next_job=job_repo.claim_next_job,
        expire_stale_reviews=job_repo.expire_stale_reviews,
        setup_tracing=setup_tracing,
        job_trace=job_trace,
        record_diagnostic=record_diagnostic,
        flush_spans=flush_spans,
        close_pools=close_pools,
        relay_loop=task_queue.relay_loop,
        consume_forever=task_queue.consume_forever,
    )