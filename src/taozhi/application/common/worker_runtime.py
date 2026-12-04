"""Worker 运行期接口：任务守护进程只依赖该契约，不直接访问基础设施。"""
from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Any, Callable, Protocol


class WorkerRuntime(Protocol):
    """任务守护进程所需的基础设施能力。"""

    def connection(self) -> AbstractContextManager[Any]:
        """返回数据库事务上下文。"""
        ...

    def renew_lease(self, job: dict, worker_id: str, lease_seconds: int) -> None:
        """续约任务租约。"""
        ...

    def heartbeat(self, worker_id: str) -> None:
        """上报 Worker 心跳。"""
        ...

    def get_job_for_update(self, job_id: str) -> dict | None:
        """锁定并读取任务。"""
        ...

    def mark_job_failed_or_cancelled(self, conn: Any, job: dict, status: str, message: str) -> None:
        """写入任务失败/取消终态。"""
        ...

    def mark_document_ingest_failed(self, conn: Any, document_id: str, version: int, message: str) -> None:
        """标记资料解析失败。"""
        ...

    def claim_next_job(self, worker_id: str) -> dict | None:
        """认领下一条任务。"""
        ...

    def expire_stale_reviews(self) -> None:
        """清理过期审批。"""
        ...

    def setup_tracing(self) -> None:
        """初始化追踪。"""
        ...

    def job_trace(self, tenant_id: str, job_id: str, run_version: int, name: str) -> AbstractContextManager[Any]:
        """打开任务追踪上下文。"""
        ...

    def record_diagnostic(self, code: str, status: str, exc: BaseException | None = None) -> None:
        """记录诊断。"""
        ...

    def flush_spans(self) -> None:
        """刷新跨度。"""
        ...

    def close_pools(self) -> None:
        """关闭连接池。"""
        ...

    def relay_loop(self, *, stop_event: Any) -> None:
        """运行 Kafka 中继循环。"""
        ...

    def consume_forever(self, handler: Callable[[dict], None], sweep: Callable[[], None],
                        *, worker_id: str, stop_event: Any) -> None:
        """运行 Kafka 消费循环。"""
        ...


_runtime: WorkerRuntime | None = None


def configure_worker_runtime(runtime: WorkerRuntime) -> None:
    """由组合根注入 Worker 运行期。"""
    global _runtime
    _runtime = runtime


def get_worker_runtime() -> WorkerRuntime:
    """返回 Worker 运行期。"""
    if _runtime is None:
        raise RuntimeError("WorkerRuntime 未配置；请在组合根注入")
    return _runtime