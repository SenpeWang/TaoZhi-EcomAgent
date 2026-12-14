"""文档导入基础设施适配器：解析、嵌入、索引、原件归档与编号。"""

from __future__ import annotations

from taozhi.domain.interfaces.common import IdGenerator
from taozhi.domain.interfaces.documents import (
    BlobStore,
    ChunkSpec,
    DocumentParser,
    EmbeddingEncoder,
    EmbeddingUnavailable,
    LexicalIndex,
    ParsedDocument,
    ParseError,
    UnsupportedFormat,
)
from taozhi.infrastructure.knowledge import es_index
from taozhi.infrastructure.knowledge.embedding import (
    available as embed_available,
    encode_passages,
    encode_query,
)
from taozhi.infrastructure.knowledge.ingest import parse as ingest_parse
from taozhi.infrastructure.knowledge.storage import get_blob_store
from taozhi.infrastructure.persistence import document_repo, job_repo
from taozhi.infrastructure.persistence.database import database_connection, fetch_all


class OriginalDocumentParser(DocumentParser):
    """使用生产入库解析器解析 PDF/DOCX/Markdown 原件。"""

    def parse(self, data: bytes, mime_type: str) -> ParsedDocument:
        """解析原件并转换为端口值对象。"""
        if mime_type not in {
            "application/pdf",
            "text/markdown",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        }:
            raise UnsupportedFormat(mime_type)
        try:
            body, pages = ingest_parse(data, mime_type)
        except Exception as exc:
            raise ParseError(str(exc)) from exc
        return ParsedDocument(body=body, pages=pages)


class EmbeddingPassageEncoder(EmbeddingEncoder):
    """调用本地嵌入服务批量编码。"""

    def encode(self, texts: list[str]) -> list[list[float]]:
        """返回与输入等长的向量。"""
        return self.encode_passages(texts)

    def available(self) -> bool:
        """返回嵌入服务状态。"""
        return bool(embed_available())

    def encode_passages(self, texts: list[str]) -> list[list[float]]:
        """编码段落文本。"""
        if not embed_available():
            raise EmbeddingUnavailable("嵌入服务不可用")
        return [list(map(float, vector)) for vector in encode_passages(texts)]

    def encode_query(self, text: str) -> list[float]:
        """编码查询文本。"""
        if not embed_available():
            raise EmbeddingUnavailable("嵌入服务不可用")
        return [float(value) for value in encode_query(text)[0]]


class ElasticLexicalIndex(LexicalIndex):
    """把切片写入 Elasticsearch BM25 索引。"""

    def replace(self, tenant_id: str, doc_id: str, version: int, chunks: list[ChunkSpec]) -> None:
        """替换一份文档的 ES 索引；ES 不可用时入队异步补偿。"""
        del chunks
        if not es_index.available():
            with database_connection() as conn, conn.transaction():
                document_repo.enqueue_es_outbox(conn, tenant_id, doc_id, version, "upsert")
            return
        es_index.delete_chunks(doc_id, version, tenant_id=tenant_id)
        with database_connection() as conn:
            rows = fetch_all(
                conn,
                "SELECT c.id,c.tenant_id,c.document_id,c.version,c.ordinal,c.page,c.text,d.title "
                "FROM chunks c JOIN documents d ON d.id=c.document_id "
                "WHERE c.tenant_id=%s AND c.document_id=%s AND c.version=%s",
                (tenant_id, doc_id, version),
            )
        es_index.index_chunks(rows)

    def delete(self, tenant_id: str, doc_id: str, version: int) -> None:
        """删除一份文档的 ES 索引。"""
        if es_index.available():
            es_index.delete_chunks(doc_id, version, tenant_id=tenant_id)


class StorageBlobStore(BlobStore):
    """通过统一 BlobStore 归档原件。"""

    def __init__(self) -> None:
        """延迟初始化并复用底层存储客户端。"""
        self._store = None

    def _resolve_store(self):
        """按需初始化并缓存统一 BlobStore 实例，避免批量导入重复握手。"""
        if self._store is None:
            self._store = get_blob_store()
        return self._store

    def put(self, tenant_id: str, blob_name: str, data: bytes) -> None:
        """写入原件。"""
        self._resolve_store().put_blob(tenant_id, blob_name, data)

    def open(self, tenant_id: str, blob_name: str) -> bytes:
        """读取原件。"""
        return self._resolve_store().open_blob(tenant_id, blob_name)

    def remove(self, tenant_id: str, blob_name: str) -> None:
        """清理原件（用于导入失败补偿）。"""
        self._resolve_store().remove_blob(tenant_id, blob_name)


class JobIdGenerator(IdGenerator):
    """使用现有编号生成器生成文档附件编号。"""

    def new(self, prefix: str) -> str:
        """生成新编号。"""
        return job_repo.generate_id(prefix)
