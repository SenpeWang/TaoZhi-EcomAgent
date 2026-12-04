"""Worker 运行期适配器：把数据库、任务队列与追踪能力接到应用契约。"""
from __future__ import annotations

from typing import Any, Callable

from taozhi.infrastructure import task_queue
from taozhi.infrastructure.observability.span_writer import flush_spans
from taozhi.infrastructure.observability.tracing import job_trace, record_diagnostic, setup_tracing
from taozhi.infrastructure.persistence import document_repo, job_repo
from taozhi.infrastructure.persistence.database import close_pools, database_connection


class InfrastructureWorkerRuntime:
    """Worker 运行期基础设施适配器。"""

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        return database_connection()

    def renew_lease(self, job: dict, worker_id: str, lease_seconds: int) -> None:
        """续约任务租约。"""
        with database_connection() as conn:
            job_repo.renew_lease_once(conn, job["id"], job["run_version"], worker_id, lease_seconds)

    def heartbeat(self, worker_id: str) -> None:
        """上报 Worker 心跳。"""
        with database_connection() as conn:
            job_repo.touch_worker_heartbeat(conn, worker_id, prune=True)

    def fail_job(self, job: dict, status: str, message: str) -> None:
        """在单一事务内锁定任务并写入失败/取消终态。"""
        with database_connection() as conn:
            row = job_repo.get_job_by_id(conn, job["id"], for_update=True)
            if not row or row["state"] != "running" or row["run_version"] != job["run_version"]:
                return
            job_repo.mark_job_failed_or_cancelled(conn, job, status, message)
            if job["kind"] == "ingest":
                document_repo.mark_document_ingest_failed(
                    conn, job["payload"]["document_id"], job["payload"]["version"], message)

    def claim_next_job(self, worker_id: str) -> dict | None:
        """认领下一条任务。"""
        return job_repo.claim_next_job(worker_id)

    def expire_stale_reviews(self) -> None:
        """清理过期审批。"""
        job_repo.expire_stale_reviews()

    def setup_tracing(self) -> None:
        """初始化追踪。"""
        setup_tracing()

    def job_trace(self, tenant_id: str, job_id: str, run_version: int, name: str) -> Any:
        """打开任务追踪上下文。"""
        return job_trace(tenant_id, job_id, run_version, name)

    def record_diagnostic(self, code: str, status: str, exc: BaseException | None = None) -> None:
        """记录诊断。"""
        record_diagnostic(code, status, exc)

    def flush_spans(self) -> None:
        """刷新跨度。"""
        flush_spans()

    def close_pools(self) -> None:
        """关闭连接池。"""
        close_pools()

    def relay_loop(self, *, stop_event: Any) -> None:
        """运行 Kafka 中继循环。"""
        task_queue.relay_loop(stop_event=stop_event)

    def consume_forever(self, handler: Callable[[dict], None], sweep: Callable[[], None],
                        *, worker_id: str, stop_event: Any) -> None:
        """运行 Kafka 消费循环。"""
        task_queue.consume_forever(handler, sweep, worker_id=worker_id, stop_event=stop_event)


def configure_default_worker_runtime() -> None:
    """配置默认 Worker 运行期。"""
    configure_worker_runtime(InfrastructureWorkerRuntime())