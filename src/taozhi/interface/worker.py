"""后台异步任务守护进程：队列认领、租约续期、优雅停机与任务分发执行。"""

from __future__ import annotations

import logging
import secrets
import signal
import threading
import time
from pathlib import Path

from opentelemetry import context as otel_context

from taozhi.application.bi.service import execute_bi_question
from taozhi.application.common.guard import guard_store
from taozhi.application.common.guard_context import use_guard_store
from taozhi.application.common.worker_runtime import get_worker_runtime
from taozhi.application.documents.ingestion import process_ingestion_job
from taozhi.application.evaluation.execution import process_evaluation_job
from taozhi.application.research.host import service as research_host_service
from taozhi.application.services.ask_service import process_question_job
from taozhi.config import load_config
from taozhi.domain.errors import Denied
from taozhi.domain.interfaces.ports import (
    get_bi_store,
    get_document_store,
    get_evaluation_store,
    get_research_store,
)
from taozhi.interface.container import bootstrap_runtime

bootstrap_runtime(worker=True)

_LOG = logging.getLogger(__name__)
STOP = threading.Event()
WORKER = "worker_" + secrets.token_hex(8)
HEARTBEAT_FILE = Path("/tmp/worker.heartbeat")


def _touch_heartbeat_file() -> None:
    """刷新容器本地心跳时间戳供健康检查探针验证存活。"""
    try:
        HEARTBEAT_FILE.write_text(f"{time.time():.3f}\n", encoding="utf-8")
    except OSError:
        pass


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
    _touch_heartbeat_file()


def run_job(job: dict) -> None:
    """在独立租约保护下路由执行资料解析、自主调研或问答任务。"""
    done = threading.Event()
    runtime = get_worker_runtime()
    scope = runtime.job_trace(
        job["tenant_id"],
        job["id"],
        job["run_version"],
        f"task.{job['kind']}",
    )
    try:
        with scope:
            thread = threading.Thread(
                target=renew_job_lease, args=(job, done, otel_context.get_current()), daemon=True
            )
            thread.start()
            try:
                with use_guard_store(guard_store()):
                    if job["kind"] == "ingest":
                        process_ingestion_job(get_document_store(), job)
                    elif job["kind"] == "bi":
                        execute_bi_question(get_bi_store(), job)
                    elif job["kind"] == "research":
                        research_host_service.run_research_job(get_research_store(), job)
                    elif job["kind"] == "evaluation":
                        process_evaluation_job(get_evaluation_store(), job)
                    else:
                        process_question_job(job)
            finally:
                done.set()
                thread.join(timeout=2)
    except Exception as exc:
        message = (
            exc.message
            if isinstance(exc, Denied)
            else f"任务处理失败（{type(exc).__name__}），请重试或联系管理员"
        )
        status = "cancelled" if job.get("cancel_requested") else "failed"
        runtime.fail_job(job, status, message)
        _LOG.error("任务执行失败（任务=%s，异常类型=%s）", job["id"], type(exc).__name__)


def process_next_job() -> bool:
    """尝试认领并执行队列中的下一条待处理任务。"""
    job = get_worker_runtime().claim_next_job(WORKER)
    if not job:
        return False
    run_job(job)
    return True


def _reconcile_es_outbox() -> None:
    """对账并重试失败的 ES 发布/删除 Outbox 同步任务，不在网络 I/O 期间占用数据库连接。"""
    doc_store = get_document_store()
    if not doc_store.es_index.available():
        return
    work_items: list[tuple[dict, list[dict] | None]] = []
    with doc_store.connection() as conn:
        pending = doc_store.document_repo.claim_es_outbox(conn, limit=20)
        for item in pending:
            rows = (
                None
                if item["op"] == "delete"
                else doc_store.document_repo.list_version_chunks_for_index(
                    conn, item["document_id"], item["version"]
                )
            )
            work_items.append((item, rows))
    if not work_items:
        return
    outcomes: list[tuple[str, str | None]] = []
    for item, rows in work_items:
        try:
            if item["op"] == "delete":
                doc_store.es_index.delete_chunks(item["document_id"], tenant_id=item["tenant_id"])
            else:
                doc_store.es_index.delete_chunks(item["document_id"], tenant_id=item["tenant_id"])
                if rows:
                    doc_store.es_index.index_chunks(rows)
            outcomes.append((item["id"], None))
        except Exception as exc:
            outcomes.append((item["id"], f"{type(exc).__name__}: {exc}"))
    with doc_store.connection() as conn:
        for outbox_id, err in outcomes:
            if err is None:
                doc_store.document_repo.mark_es_outbox_done(conn, outbox_id)
            else:
                doc_store.document_repo.mark_es_outbox_retry(conn, outbox_id, err)


def sweep() -> None:
    """Kafka 消费空窗对账回调：续报心跳、租约过期回收重入队、ES Outbox 补偿与调研对账。"""
    heartbeat()
    get_worker_runtime().reclaim_stale_jobs(requeue_expired=True)
    try:
        _reconcile_es_outbox()
    except Exception as exc:
        _LOG.warning("ES Outbox 对账失败 (%s): %s", type(exc).__name__, exc)
    try:
        research_host_service.dispatch_pending_runs(get_research_store())
    except Exception as exc:
        _LOG.warning("调研 Run 调度对账失败 (%s): %s", type(exc).__name__, exc)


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
    _touch_heartbeat_file()
    _LOG.info("企业任务进程已启动")
    cfg = load_config()
    bg_threads: list[threading.Thread] = []
    if cfg.kafka_enabled:
        relay_t = threading.Thread(
            target=runtime.relay_loop, kwargs={"stop_event": STOP}, daemon=True
        )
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
                if cfg.kafka_enabled or not process_next_job():
                    STOP.wait(idle)
            except Exception as exc:
                _LOG.warning("任务进程正在重连（%s）", type(exc).__name__)
                STOP.wait(3)
    finally:
        STOP.set()
        for t in bg_threads:
            t.join(timeout=15)
        runtime.flush_spans()
        runtime.close_pools()


if __name__ == "__main__":
    main()
