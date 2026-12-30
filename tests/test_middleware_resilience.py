"""第一阶段可靠性修复回归测试：ES Outbox、MinIO 公网签名、SSE 鉴权节流与健康检查。"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from taozhi.application.documents import service as document_service
from taozhi.application.services import admin_service
from taozhi.infrastructure.knowledge import storage
from taozhi.infrastructure.persistence import document_repo
from taozhi.interface.routers import tasks as tasks_router


@contextmanager
def _fake_conn():
    """返回占位上下文连接对象。"""
    yield object()


def _principal():
    """构造拥有超级权限的最小 Principal 替身。"""
    return SimpleNamespace(
        id="u1",
        tenant_id="t1",
        superuser=True,
        role_level=4,
        nodes={"root": {"id": "root", "kind": "company"}},
        root="root",
        manages=lambda _node_id: True,
        covers=lambda _a, _b: False,
    )


def test_enqueue_es_outbox_returns_id_and_propagates_errors(monkeypatch) -> None:
    """Outbox 写入成功返回主键，异常不再静默吞没。"""
    monkeypatch.setattr(document_repo, "fetch_one", lambda *args, **kwargs: {"id": 42})
    assert document_repo.enqueue_es_outbox(object(), "t1", "d1", 2, "upsert") == 42

    def _boom(*args, **kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(document_repo, "fetch_one", _boom)
    with pytest.raises(RuntimeError, match="db down"):
        document_repo.enqueue_es_outbox(object(), "t1", "d1", 2, "upsert")


@pytest.mark.parametrize("es_raises", [False, True])
def test_decide_approval_marks_es_outbox_done_only_after_es_sync(es_raises: bool) -> None:
    """发布直写 ES 成功后标记 Outbox 完成，失败时保留待重试状态。"""
    marked_done: list[int] = []
    es_index = SimpleNamespace(
        available=lambda: True,
        delete_chunks=MagicMock(),
        index_chunks=MagicMock(side_effect=RuntimeError("es down") if es_raises else None),
    )
    approval = {
        "id": "a1",
        "kind": "publish",
        "state": "pending",
        "target_id": "d1",
        "node_id": "root",
        "required_role": "leader",
        "requested_by": "u2",
        "payload": {"expected_acl": 1, "expected_version": 2},
    }
    doc = {
        "id": "d1",
        "acl_version": 1,
        "current_version": 2,
        "level": 1,
        "state": "review",
    }
    store = SimpleNamespace(
        connection=_fake_conn,
        access=SimpleNamespace(
            get_document=lambda _c, _p, _id: doc,
            can_write=lambda _c, _p, _d: True,
            audit=MagicMock(),
        ),
        admin_repo=SimpleNamespace(
            get_approval_for_update=lambda _c, _t, _a: approval,
            invalidate_authorization=MagicMock(),
            finalize_approval=MagicMock(),
        ),
        document_repo=SimpleNamespace(
            lock_document=lambda _c, _id: doc,
            has_version_chunks=lambda _c, _id, _v: True,
            publish_document_state=MagicMock(),
            enqueue_es_outbox=lambda *_args: 7,
            mark_es_outbox_done=lambda _c, oid: marked_done.append(oid),
            list_version_chunks_for_index=lambda _c, _id, _v: [{"id": "c1"}],
        ),
        es_index=es_index,
        semantic_cache=lambda: SimpleNamespace(invalidate=MagicMock()),
    )
    admin_service.decide_approval(store, _principal(), "a1", approve=True, comment="ok")
    assert marked_done == ([] if es_raises else [7])


@pytest.mark.parametrize(
    ("es_available", "es_raises"), [(True, False), (True, True), (False, False)]
)
def test_delete_document_marks_es_outbox_done_only_when_es_succeeds(
    es_available: bool, es_raises: bool
) -> None:
    """删除直删 ES 成功后标记 Outbox 完成，不可用或异常时保留 pending。"""
    marked_done: list[int] = []
    doc = {
        "id": "d1",
        "node_id": "root",
        "level": 1,
        "state": "published",
        "published_version": 3,
        "current_version": 3,
    }
    store = SimpleNamespace(
        connection=_fake_conn,
        access=SimpleNamespace(
            get_document=lambda _c, _p, _id: doc,
            can_write=lambda _c, _p, _d: True,
            audit=MagicMock(),
        ),
        admin_repo=SimpleNamespace(invalidate_authorization=MagicMock()),
        document_repo=SimpleNamespace(
            lock_document=lambda _c, _id: doc,
            mark_document_deleted=MagicMock(),
            enqueue_es_outbox=lambda *_args: 9,
            mark_es_outbox_done=lambda _c, oid: marked_done.append(oid),
        ),
        es_index=SimpleNamespace(
            available=lambda: es_available,
            delete_chunks=MagicMock(side_effect=RuntimeError("es down") if es_raises else None),
        ),
        semantic_cache=lambda: SimpleNamespace(invalidate=MagicMock()),
    )
    document_service.delete_document(store, _principal(), "d1")
    expected = [9] if (es_available and not es_raises) else []
    assert marked_done == expected


def test_minio_presign_url_uses_public_endpoint_without_public_region_probe(monkeypatch) -> None:
    """配置公网端点时使用公开域名客户端签名，并复用内网客户端的 region。"""
    created: list[dict] = []

    class _FakeMinio:
        def __init__(self, endpoint, access_key, secret_key, **kwargs):
            self.endpoint = endpoint
            self.kwargs = kwargs
            created.append({"endpoint": endpoint, "kwargs": kwargs})

        def _get_region(self, bucket):
            assert self.endpoint == "minio:19000"
            assert bucket == "docs"
            return "us-east-1"

        def presigned_get_object(self, bucket, key, expires):
            scheme = "https" if self.kwargs.get("secure") else "http"
            return f"{scheme}://{self.endpoint}/{bucket}/{key}?ttl={int(expires.total_seconds())}"

    monkeypatch.setattr("minio.Minio", _FakeMinio)
    store = storage.MinioBlobStore.__new__(storage.MinioBlobStore)
    store.cfg = SimpleNamespace(
        minio_endpoint="minio:19000",
        minio_public_endpoint="https://files.example.com",
        minio_access_key="ak",
        minio_secret_key="sk",
        minio_secure=False,
        minio_bucket="docs",
        presign_ttl=300,
    )
    store.client = _FakeMinio("minio:19000", "ak", "sk", secure=False)
    store._public_client = None

    url = store.presign_url("t1", "a.pdf")
    assert url == "https://files.example.com/docs/t1/a.pdf?ttl=300"
    assert created[-1]["endpoint"] == "files.example.com"
    assert created[-1]["kwargs"]["secure"] is True
    assert created[-1]["kwargs"]["region"] == "us-east-1"

    url2 = store.presign_url("t1", "b.pdf")
    assert url2 == "https://files.example.com/docs/t1/b.pdf?ttl=300"
    assert len(created) == 2


def test_get_blob_store_cache_key_includes_public_endpoint(monkeypatch) -> None:
    """修改 minio_public_endpoint 必须使单例缓存失效重建。"""
    calls: list[str] = []

    class _FakeStore:
        def __init__(self, cfg):
            calls.append(cfg.minio_public_endpoint)

    monkeypatch.setattr(storage, "MinioBlobStore", _FakeStore)
    monkeypatch.setattr(storage, "_CACHED_STORE", None)
    monkeypatch.setattr(storage, "_CACHED_STORE_KEY", None)

    endpoints = iter(["https://a.example.com", "https://b.example.com"])
    monkeypatch.setattr(
        storage,
        "load_config",
        lambda: SimpleNamespace(
            mode="production",
            minio_enabled=True,
            minio_endpoint="minio:19000",
            minio_public_endpoint=next(endpoints),
            minio_bucket="docs",
            minio_secure=False,
            private_dir="/tmp",
        ),
    )
    storage.get_blob_store()
    storage.get_blob_store()
    assert calls == ["https://a.example.com", "https://b.example.com"]


def test_tasks_sse_throttles_identity_checks(monkeypatch) -> None:
    """SSE 轮询在 5 秒窗口内不重复调用 identity 查库鉴权。"""
    auth_calls = 0
    reads = 0
    fake_clock = [0.0]

    def _fake_identity(_req):
        nonlocal auth_calls
        auth_calls += 1
        return _principal()

    def _fake_read_stream_page(_store, _p, _task_id, cursor, **_kwargs):
        nonlocal reads
        reads += 1
        terminal = {"id": "j1", "state": "completed"} if reads >= 3 else None
        return SimpleNamespace(
            cursor=cursor + 1,
            run_version=1,
            output_allowed=True,
            events=[],
            terminal=terminal,
            has_more=False,
        )

    async def _fast_sleep(_seconds):
        fake_clock[0] += 1.0

    monkeypatch.setattr(tasks_router, "identity", _fake_identity)
    monkeypatch.setattr(tasks_router.task_output, "read_stream_page", _fake_read_stream_page)
    monkeypatch.setattr(tasks_router, "load_config", lambda: SimpleNamespace(task_timeout=60.0))
    monkeypatch.setattr(tasks_router.time, "monotonic", lambda: fake_clock[0])
    monkeypatch.setattr(tasks_router.asyncio, "sleep", _fast_sleep)

    class _FakeRequest:
        async def is_disconnected(self):
            return False

    async def _collect():
        resp = await tasks_router.events(
            "j1", _FakeRequest(), after=0, last_event_id=None, p=_principal(), store=object()
        )
        return [chunk async for chunk in resp.body_iterator]

    chunks = asyncio.run(_collect())
    assert auth_calls == 0
    assert reads == 3
    assert any("event: done" in str(c) for c in chunks)


@pytest.mark.parametrize(
    ("active_workers", "embedding_ok", "expected_degraded"),
    [(2, True, False), (0, True, True), (2, False, True)],
)
def test_health_status_reports_workers_embedding_and_degraded(
    active_workers: int, embedding_ok: bool, expected_degraded: bool
) -> None:
    """健康检查如实返回在线 Worker 数、运行任务数、依赖状态与降级标志。"""
    store = SimpleNamespace(
        connection=_fake_conn,
        admin_repo=SimpleNamespace(find_tenant_by_code=lambda _c, _code: {"id": "t1"}),
        job_repo=SimpleNamespace(
            count_active_workers=lambda _c: active_workers,
            count_running_workers=lambda _c: 1,
        ),
        embedding=SimpleNamespace(available=lambda: embedding_ok),
    )
    payload = admin_service.get_health_status(store)
    assert payload["status"] == "ok"
    assert payload["active_workers"] == active_workers
    assert payload["running_jobs"] == 1
    assert payload["dependencies"] == {"database": True, "embedding": embedding_ok}
    assert payload["degraded"] is expected_degraded
