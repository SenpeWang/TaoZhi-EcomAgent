"""文档导入服务 TDD：使用 fake ports 验证用例，不访问数据库。"""

from __future__ import annotations

from taozhi.application.documents.import_service import DocumentImportService
from taozhi.domain.interfaces.documents import ChunkSpec, DocumentSpec, ParsedDocument
from taozhi.infrastructure.knowledge.chunker import StructureAwareChunker


class _Repo:
    """_Repo 测试桩。"""

    def __init__(self):
        """__init__ 测试桩。"""
        self.saved = []

    def resolve_tenant(self, tenant_code: str) -> str:
        """resolve_tenant 测试桩。"""
        return "tenant_1"

    def admin_creator(self, tenant_id: str) -> str:
        """admin_creator 测试桩。"""
        return "user_admin"

    def purge_business_documents(self, tenant_id: str) -> int:
        """purge_business_documents 测试桩。"""
        return 3

    def save(self, tenant_id, creator_id, spec, body, content_hash, blob_name, chunks, vectors):
        """save 测试桩。"""
        self.saved.append((spec, body, content_hash, blob_name, chunks, vectors))


class _Parser:
    """_Parser 测试桩。"""

    def parse(self, data: bytes, mime_type: str) -> ParsedDocument:
        """parse 测试桩。"""
        text = data.decode("utf-8")
        return ParsedDocument(body=text, pages=[(1, text)])


class _Embeddings:
    """_Embeddings 测试桩。"""

    def encode(self, texts: list[str]) -> list[list[float]]:
        """encode 测试桩。"""
        return [[0.1, 0.2] for _ in texts]


class _Index:
    """_Index 测试桩。"""

    def __init__(self):
        """__init__ 测试桩。"""
        self.replaced = []

    def replace(self, tenant_id: str, doc_id: str, version: int, chunks: list[ChunkSpec]) -> None:
        """replace 测试桩。"""
        self.replaced.append((doc_id, chunks))

    def delete(self, tenant_id: str, doc_id: str, version: int) -> None:
        """delete 测试桩。"""
        return None


class _Blobs:
    """_Blobs 测试桩。"""

    def __init__(self):
        """__init__ 测试桩。"""
        self.names = []

    def put(self, tenant_id: str, blob_name: str, data: bytes) -> None:
        """put 测试桩。"""
        self.names.append(blob_name)

    def open(self, tenant_id: str, blob_name: str) -> bytes:
        """open 测试桩。"""
        return b""

    def remove(self, tenant_id: str, blob_name: str) -> None:
        """remove 测试桩。"""
        if blob_name in self.names:
            self.names.remove(blob_name)


class _Ids:
    """_Ids 测试桩。"""

    def new(self, prefix: str) -> str:
        """new 测试桩。"""
        return f"{prefix}_1"


def _service(repo=None, index=None, blobs=None):
    """_service 测试桩。"""
    return DocumentImportService(
        repository=repo or _Repo(),
        parser=_Parser(),
        embeddings=_Embeddings(),
        index=index or _Index(),
        blobs=blobs or _Blobs(),
        ids=_Ids(),
        chunker=StructureAwareChunker(),
        chunk_max_tokens=200,
        chunk_overlap_tokens=0,
    )


def test_import_parses_and_persists_without_repository_access():
    """服务通过端口完成解析、切片、向量、归档与索引编排。"""
    repo, index, blobs = _Repo(), _Index(), _Blobs()
    service = _service(repo, index, blobs)
    spec = DocumentSpec(
        "DOC_001",
        "GOV-001",
        "制度",
        "企业治理",
        2,
        "company",
        True,
        "application/pdf",
        "documents/GOV-001.pdf",
    )
    result = service.import_documents("mofa", [(spec, "# 标题\n\n正文内容".encode())], purge=True)
    assert result.imported == 1 and result.purged == 3 and result.chunks == 1
    assert repo.saved[0][0].doc_id == "DOC_001"
    assert repo.saved[0][1].startswith("# 标题")
    assert repo.saved[0][4][0].text.startswith("[《制度》 分类:企业治理")
    assert blobs.names == ["blob_1.pdf"]
    assert index.replaced[0][0] == "DOC_001"


def test_es_delete_chunks_uses_boolean_refresh_and_skips_missing_index(monkeypatch):
    """ES 9.x delete_by_query 仅接受布尔 refresh，且索引不存在时直接跳过。"""
    from types import SimpleNamespace

    from taozhi.infrastructure.knowledge import es_index

    calls: list[dict] = []
    state = {"exists": False}
    fake_es = SimpleNamespace(
        indices=SimpleNamespace(exists=lambda *, index: state["exists"]),
        delete_by_query=lambda **kwargs: calls.append(kwargs),
    )
    monkeypatch.setattr(es_index, "_client", lambda: (fake_es, "chunks"))

    es_index.delete_chunks("DOC_001", 1, tenant_id="mofa")
    assert calls == []

    state["exists"] = True
    es_index.delete_chunks("DOC_001", 1, tenant_id="mofa")
    assert len(calls) == 1
    assert calls[0]["refresh"] is True
    assert {"term": {"tenant_id": "mofa"}} in calls[0]["query"]["bool"]["filter"]


def test_es_ensure_index_ignores_concurrent_already_exists(monkeypatch):
    """并发或超时重试创建同索引时，ensure_index 幂等忽略 resource_already_exists_exception。"""
    from types import SimpleNamespace

    from taozhi.infrastructure.knowledge import es_index

    health_calls: list[dict] = []

    def create_already_exists(**kwargs):
        """模拟 ES 超时重试返回索引已存在异常。"""
        raise RuntimeError(
            "BadRequestError(400, 'resource_already_exists_exception', 'index [chunks] already exists')"
        )

    fake_es = SimpleNamespace(
        indices=SimpleNamespace(
            exists=lambda *, index: False,
            analyze=lambda **kwargs: None,
            create=create_already_exists,
        ),
        cluster=SimpleNamespace(health=lambda **kwargs: health_calls.append(kwargs)),
    )
    monkeypatch.setattr(es_index, "_client", lambda: (fake_es, "chunks"))

    es_index.ensure_index()
    assert len(health_calls) == 1
    assert health_calls[0]["index"] == "chunks"


def test_minio_blob_store_retries_transient_503_and_stops_on_403():
    """MinioBlobStore 使用 tenacity 对 503/瞬态错误指数退避重试并每轮重建 BytesIO，对 403 立即失败。"""
    from types import SimpleNamespace

    import pytest
    from minio.error import S3Error
    from urllib3.exceptions import ResponseError

    from taozhi.infrastructure.knowledge.storage import MinioBlobStore, _is_transient_minio_error

    store = MinioBlobStore.__new__(MinioBlobStore)
    store.cfg = SimpleNamespace(minio_bucket="ecom-private")
    store._retry_attempts = 5
    store._retry_base_wait = 0.0
    store._retry_max_wait = 0.0

    attempts = {"count": 0, "payloads": [], "mode": "transient"}

    def fake_put_object(bucket, key, stream, length):
        """模拟前三次瞬态故障、第四次成功，以及 403 非瞬态错误。"""
        data = stream.read()
        attempts["count"] += 1
        if attempts["mode"] == "forbidden":
            raise S3Error(
                SimpleNamespace(status=403),
                "AccessDenied",
                "denied",
                f"/{bucket}/{key}",
                "req-2",
                "host-1",
            )
        if attempts["count"] == 1:
            raise ResponseError("too many 503 error responses")
        if attempts["count"] == 2:
            raise S3Error(
                SimpleNamespace(status=503),
                "InsufficientWriteQuorum",
                "storage resources insufficient",
                f"/{bucket}/{key}",
                "req-1",
                "host-1",
            )
        if attempts["count"] == 3:
            raise S3Error(
                SimpleNamespace(status=400),
                "IncompleteBody",
                "You did not provide the number of bytes specified by the Content-Length HTTP header.",
                f"/{bucket}/{key}",
                "req-3",
                "host-1",
            )
        attempts["payloads"].append((bucket, key, data, length))

    store.client = SimpleNamespace(put_object=fake_put_object)
    store.put_blob("t1", "doc.pdf", b"pdf-bytes")
    assert attempts["count"] == 4
    assert attempts["payloads"] == [("ecom-private", "t1/doc.pdf", b"pdf-bytes", 9)]

    attempts["count"] = 0
    attempts["mode"] = "forbidden"
    with pytest.raises(S3Error):
        store.put_blob("t1", "doc.pdf", b"pdf-bytes")
    assert attempts["count"] == 1
    assert _is_transient_minio_error(
        S3Error(SimpleNamespace(status=429), "SlowDownWrite", "unwritable", "/k", "req-4", "host-1")
    )
    assert _is_transient_minio_error(
        S3Error(SimpleNamespace(status=503), "SlowDownRead", "unreadable", "/k", "req-5", "host-1")
    )


def test_es_drop_index_ignores_timeout_retry_not_found(monkeypatch):
    """ES delete 超时重试返回 index_not_found_exception 时，drop_index 幂等视作已清理。"""
    from types import SimpleNamespace

    from taozhi.infrastructure.knowledge import es_index

    def delete_not_found(**kwargs):
        """模拟首次删除成功但超时重试触发 404。"""
        raise RuntimeError(
            "NotFoundError(404, 'index_not_found_exception', 'no such index [chunks]')"
        )

    fake_es = SimpleNamespace(
        indices=SimpleNamespace(
            exists=lambda *, index: True,
            delete=delete_not_found,
        ),
    )
    monkeypatch.setattr(es_index, "_client", lambda: (fake_es, "chunks"))

    assert es_index.drop_index() == "chunks"
