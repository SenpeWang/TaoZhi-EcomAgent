"""后台异步任务守护进程：队列认领、租约续期、优雅停机与任务分发执行。"""
from __future__ import annotations

from taozhi.interface.container import bootstrap_runtime

import logging
import secrets
import signal
import threading
from contextlib import nullcontext

from opentelemetry import context as otel_context

from taozhi.application.documents.ingestion import process_ingestion_job
from taozhi.domain.interfaces.document_store import get_document_store
from taozhi.application.evaluation.execution import process_evaluation_job
from taozhi.application.rag.execution import process_question_job
from taozhi.application.research.execution import process_research_job
from taozhi.domain.interfaces.research import get_research_store
from taozhi.application.common.guard import guard_store
from taozhi.application.common.guard_context import use_guard_store
from taozhi.domain.interfaces.evaluation_store import get_evaluation_store
from taozhi.domain.interfaces.services import get_services_store
from taozhi.config import load_config
from taozhi.domain.errors import Denied
from taozhi.application.common.worker_runtime import get_worker_runtime


bootstrap_runtime(worker=True)

_LOG = logging.getLogger(__name__)
STOP = threading.Event()
WORKER = "worker_" + secrets.token_hex(8)


def renew_job_lease(job: dict, done: threading.Event, parent_context) -> None:
    """周期续约运行中任务租约与 Worker 心跳。

    Args:
        job: 正在执行的任务记录字典。
        done: 任务结束通知事件，置位后退出续约循环。
        parent_context: 当前执行的 OTel 上下文。
    """
    runtime = get_worker_runtime()
    wid = job.get("worker_id") or WORKER
    lease_seconds = load_config().lease_seconds
    while not done.wait(10):
        try:
            runtime.renew_lease(job, wid, lease_seconds)
        except Exception as exc:
            token = otel_context.attach(parent_context)
            try:
                runtime.record_diagnostic("workflow.lease", "retry", exc)
            finally:
                otel_context.detach(token)


def heartbeat() -> None:
    """上报 Worker 存活心跳并清理 1 天前过期节点。"""
    get_worker_runtime().heartbeat(WORKER)


def run_job(job: dict) -> None:
    """在独立租约保护下路由执行资料解析、自主调研或问答任务。"""
    done = threading.Event()
    runtime = get_worker_runtime()
    scope = nullcontext() if job["kind"] == "ingest" else runtime.job_trace(
        job["tenant_id"], job["id"], job["run_version"], f"task.{job['kind']}",
    )
    try:
        with scope:
            thread = threading.Thread(target=renew_job_lease, args=(job, done, otel_context.get_current()), daemon=True)
            thread.start()
            try:
                with use_guard_store(guard_store()):
                    if job["kind"] == "ingest":
                        process_ingestion_job(get_document_store(), job)
                    elif job["kind"] == "research":
                        process_research_job(get_research_store(), job, get_services_store())
                    elif job["kind"] == "evaluation":
                        process_evaluation_job(get_evaluation_store(), job)
                    else:
                        process_question_job(job)
            finally:
                done.set()
                thread.join(timeout=2)
    except Exception as exc:
        message = exc.message if isinstance(exc, Denied) else f"任务处理失败（{type(exc).__name__}），请重试或联系管理员"
        row = runtime.get_job_for_update(job["id"])
        if row and row["state"] == "running" and row["run_version"] == job["run_version"]:
            status = "cancelled" if row["cancel_requested"] else "failed"
            with runtime.connection() as conn:
                runtime.mark_job_failed_or_cancelled(conn, job, status, message)
                if job["kind"] == "ingest":
                    runtime.mark_document_ingest_failed(
                        conn, job["payload"]["document_id"], job["payload"]["version"], message
                    )
        _LOG.error("任务执行失败（任务=%s，异常类型=%s）", job["id"], type(exc).__name__)


def process_next_job() -> bool:
    """尝试认领并执行队列中的下一条待处理任务。"""
    job = get_worker_runtime().claim_next_job(WORKER)
    if not job:
        return False
    run_job(job)
    return True


def sweep() -> None:
    """Kafka 消费空窗对账回调：续报心跳、超时复核清理并补认领遗留任务。"""
    heartbeat()
    get_worker_runtime().expire_stale_reviews()
    process_next_job()


def main() -> None:
    """Worker 守护进程主循环入口，支持单一信号量下的优雅停机与线程回收。"""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    signal.signal(signal.SIGINT, lambda *_: STOP.set())
    runtime = get_worker_runtime()
    runtime.setup_tracing()
    _LOG.info("企业任务进程已启动")
    cfg = load_config()
    bg_threads: list[threading.Thread] = []
    if cfg.kafka_enabled:
        relay_t = threading.Thread(target=runtime.relay_loop, kwargs={"stop_event": STOP}, daemon=True)
        consume_t = threading.Thread(
            target=runtime.consume_forever,
            args=(run_job, sweep),
            kwargs={"worker_id": WORKER, "stop_event": STOP},
            daemon=True,
        )
        relay_t.start()
        consume_t.start()
        bg_threads.extend([relay_t, consume_t])
        idle = 3
    else:
        idle = 1

    try:
        while not STOP.is_set():
            try:
                heartbeat()
                if not process_next_job():
                    STOP.wait(idle)
            except Exception as exc:
                _LOG.warning("任务进程正在重连（%s）", type(exc).__name__)
                STOP.wait(3)
    finally:
        STOP.set()
        for t in bg_threads:
            t.join(timeout=5)
        runtime.flush_spans()
        runtime.close_pools()


if __name__ == "__main__":
    main()
