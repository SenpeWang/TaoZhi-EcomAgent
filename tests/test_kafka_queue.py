"""Kafka 任务事件层与 Outbox Relay 机制集成验证。"""

import time

import pytest

from taozhi.config import load_config
from taozhi.infrastructure.persistence.database import database_connection, fetch_one
from taozhi.infrastructure.persistence.job_repo import claim_job_by_id
from taozhi.infrastructure.task_queue import ensure_topic, publish_pending


def test_kafka_topic_and_outbox_relay():
    """测试 Kafka 主题初始化与 Transactional Outbox 投递闭环。"""
    cfg = load_config()
    try:
        from kafka import KafkaConsumer

        consumer = KafkaConsumer(
            bootstrap_servers=cfg.kafka_brokers.split(","), request_timeout_ms=3000
        )
        consumer.close()
    except Exception:
        pytest.skip("Kafka Broker 未启动或不可达，跳过集成测试")

    ensure_topic()

    test_job_id = "job_test_kafka_relay_worker"
    with database_connection() as c:
        user = fetch_one(c, "SELECT id, tenant_id FROM users LIMIT 1")
        if not user:
            pytest.skip("数据库无用户数据，跳过")
        node = fetch_one(
            c, "SELECT id FROM org_nodes WHERE tenant_id=%s LIMIT 1", (user["tenant_id"],)
        )
        node_id = node["id"] if node else "node_root"

        c.execute(
            """INSERT INTO jobs (id, tenant_id, owner_id, owner_version, node_id, kind, state, run_version, question, fingerprint)
               VALUES (%s, %s, %s, 1, %s, 'ask', 'queued', 1, 'Kafka 测试', 'fp_kafka')
               ON CONFLICT (id) DO UPDATE SET state='queued', attempts=0, lease_until=NULL""",
            (test_job_id, user["tenant_id"], user["id"], node_id),
        )
        c.execute("DELETE FROM task_outbox WHERE job_id=%s", (test_job_id,))
        c.execute("INSERT INTO task_outbox (job_id) VALUES (%s)", (test_job_id,))

    relayed_count = publish_pending()
    assert relayed_count >= 1

    with database_connection() as c:
        row = fetch_one(c, "SELECT id FROM task_outbox WHERE job_id=%s", (test_job_id,))
        assert row is None

    if cfg.mode == "test":
        claimed = claim_job_by_id(test_job_id)
        assert claimed is not None
        assert claimed["id"] == test_job_id
        assert claimed["state"] == "running"
    else:
        completed = False
        for _ in range(50):
            time.sleep(0.2)
            with database_connection() as c:
                job = fetch_one(
                    c, "SELECT state, attempts, worker_id FROM jobs WHERE id=%s", (test_job_id,)
                )
                if job and job["state"] in ("completed", "failed"):
                    completed = True
                    break
        assert completed, f"后台 Worker 应从 Kafka 消费并完成任务，实际状态：{job}"

    with database_connection() as c:
        c.execute("DELETE FROM model_calls WHERE job_id=%s", (test_job_id,))
        c.execute("DELETE FROM task_events WHERE job_id=%s", (test_job_id,))
        c.execute("DELETE FROM task_outbox WHERE job_id=%s", (test_job_id,))
        c.execute("DELETE FROM jobs WHERE id=%s", (test_job_id,))


def test_outbox_requires_broker_ack_before_deletion(monkeypatch):
    """只要一条消息投递失败，整批待发任务就继续保留。"""
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import Mock

    from taozhi.infrastructure import task_queue

    connection = Mock()
    producer = Mock()
    confirmed, failed = Mock(), Mock()
    failed.get.side_effect = RuntimeError("代理拒绝投递")
    producer.send.side_effect = [confirmed, failed]
    monkeypatch.setattr(task_queue, "load_config", lambda: SimpleNamespace(kafka_topic="tasks"))
    monkeypatch.setattr(task_queue, "database_connection", lambda: nullcontext(connection))
    monkeypatch.setattr(
        task_queue, "fetch_all", lambda *_: [{"id": 1, "job_id": "a"}, {"id": 2, "job_id": "b"}]
    )

    with pytest.raises(RuntimeError, match="代理拒绝投递"):
        publish_pending(producer)
    connection.execute.assert_not_called()
    producer.send.side_effect = [confirmed, confirmed]
    assert publish_pending(producer) == 2
    connection.execute.assert_called_once()


def test_outbox_releases_db_connection_before_kafka_send(monkeypatch):
    """发送 Kafka 消息与 flush 期间不得持有数据库连接或行锁。"""
    from contextlib import contextmanager
    from types import SimpleNamespace
    from unittest.mock import Mock

    from taozhi.infrastructure import task_queue

    events: list[str] = []
    connection = Mock()

    @contextmanager
    def _tracked_conn():
        events.append("enter")
        try:
            yield connection
        finally:
            events.append("exit")

    producer = Mock()
    confirmed = Mock()

    def _send(*_args, **_kwargs):
        events.append("send")
        return confirmed

    producer.send.side_effect = _send
    producer.flush.side_effect = lambda timeout=None: events.append("flush")
    monkeypatch.setattr(task_queue, "load_config", lambda: SimpleNamespace(kafka_topic="tasks"))
    monkeypatch.setattr(task_queue, "database_connection", _tracked_conn)
    monkeypatch.setattr(task_queue, "fetch_all", lambda *_: [{"id": 1, "job_id": "j1"}])

    assert publish_pending(producer) == 1
    assert events == ["enter", "exit", "send", "flush", "enter", "exit"]


@pytest.mark.parametrize("requeue_expired", [False, True])
def test_reclaim_stale_jobs_handles_review_watchdog_and_requeue(
    monkeypatch, requeue_expired: bool
) -> None:
    """reclaim_stale_jobs 始终清理过期审核与不可恢复任务，仅在开启时重入队过期任务。"""
    from types import SimpleNamespace

    from taozhi.infrastructure.persistence import job_repo

    calls: list[str] = []
    executed: list[tuple[str, tuple]] = []

    class _FakeConn:
        def execute(self, sql, params=()):
            executed.append((sql, params))

    monkeypatch.setattr(
        job_repo, "load_config", lambda: SimpleNamespace(max_attempts=3, lease_seconds=60)
    )
    monkeypatch.setattr(job_repo, "expire_stale_reviews", lambda _c: calls.append("reviews") or 0)
    monkeypatch.setattr(
        job_repo,
        "_expire_unrecoverable_jobs",
        lambda _c, max_attempts: calls.append(f"expire:{max_attempts}"),
    )
    monkeypatch.setattr(
        job_repo,
        "fetch_all",
        lambda *_args: [
            {
                "tenant_id": "t1",
                "id": "j_stale",
                "run_version": 2,
                "stage": "执行租约到期，已重新入队",
                "progress": 0,
                "state": "queued",
            }
        ],
    )

    requeued = job_repo.reclaim_stale_jobs(conn=_FakeConn(), requeue_expired=requeue_expired)
    assert calls == ["reviews", "expire:3"]
    if requeue_expired:
        assert requeued == 1
        assert any("INSERT INTO task_events" in sql for sql, _ in executed)
        assert any("INSERT INTO task_outbox" in sql for sql, _ in executed)
    else:
        assert requeued == 0
        assert executed == []


def test_worker_sweep_reclaims_and_requeues_stale_jobs(monkeypatch) -> None:
    """Kafka 消费空窗 sweep 必须调用 reclaim_stale_jobs(requeue_expired=True)。"""
    from types import SimpleNamespace

    from taozhi.interface import worker as worker_mod

    captured: list[bool] = []
    runtime = SimpleNamespace(
        reclaim_stale_jobs=lambda *, requeue_expired=False: captured.append(requeue_expired) or 0
    )
    monkeypatch.setattr(worker_mod, "heartbeat", lambda: None)
    monkeypatch.setattr(worker_mod, "get_worker_runtime", lambda: runtime)
    monkeypatch.setattr(worker_mod, "_reconcile_es_outbox", lambda: None)
    monkeypatch.setattr(worker_mod, "get_research_store", lambda: object())
    monkeypatch.setattr(
        worker_mod.research_host_service, "dispatch_pending_runs", lambda _store: None
    )
    worker_mod.sweep()
    assert captured == [True]
