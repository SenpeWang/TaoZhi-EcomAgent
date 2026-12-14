"""文档导入应用服务：只依赖 ports，不直接访问数据库/存储/嵌入/ES。"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass

from taozhi.domain.interfaces.common import IdGenerator
from taozhi.domain.interfaces.documents import (
    BlobStore,
    DocumentChunker,
    DocumentParser,
    DocumentRepository,
    DocumentSpec,
    EmbeddingEncoder,
    LexicalIndex,
)

_LOG = logging.getLogger(__name__)

_MIME_SUFFIX_MAP = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "text/markdown": ".md",
    "text/plain": ".txt",
}


@dataclass(frozen=True)
class ImportResult:
    """导入统计。"""

    imported: int
    chunks: int
    purged: int


def _context_header(spec: DocumentSpec) -> str:
    """构造与在线入库一致的文档级切片上下文前缀。"""
    parts = [f"《{spec.title.strip()}》"] if spec.title.strip() else []
    if spec.category.strip():
        parts.append(f"分类:{spec.category.strip()}")
    return " ".join(parts)


class DocumentImportService:
    """按清单正常解析 PDF、切片、向量化并写入文档与 BM25 索引。"""

    def __init__(
        self,
        repository: DocumentRepository,
        parser: DocumentParser,
        embeddings: EmbeddingEncoder,
        index: LexicalIndex,
        blobs: BlobStore,
        ids: IdGenerator,
        chunker: DocumentChunker,
        chunk_max_tokens: int,
        chunk_overlap_tokens: int,
    ) -> None:
        self._repo = repository
        self._parser = parser
        self._embeddings = embeddings
        self._index = index
        self._blobs = blobs
        self._ids = ids
        self._chunker = chunker
        self._chunk_max_tokens = chunk_max_tokens
        self._chunk_overlap_tokens = chunk_overlap_tokens

    def import_documents(
        self, tenant_code: str, documents: list[tuple[DocumentSpec, bytes]], purge: bool = False
    ) -> ImportResult:
        """导入一批文档；可选先清理旧业务文档。"""
        tenant_id = self._repo.resolve_tenant(tenant_code)
        creator_id = self._repo.admin_creator(tenant_id)
        purged = self._repo.purge_business_documents(tenant_id) if purge else 0
        imported = chunks_total = 0
        for spec, data in documents:
            suffix = _MIME_SUFFIX_MAP.get(spec.mime_type)
            if suffix is None:
                raise ValueError(f"{spec.code} 不支持的文档类型: {spec.mime_type}")
            parsed = self._parser.parse(data, spec.mime_type)
            if not parsed.body.strip():
                raise ValueError(f"{spec.code} 解析正文为空")
            digest = hashlib.sha256(parsed.body.encode("utf-8")).hexdigest()
            chunks = self._chunker.split(
                parsed.pages,
                spec.doc_id,
                1,
                max_tokens=self._chunk_max_tokens,
                overlap_tokens=self._chunk_overlap_tokens,
                context_header=_context_header(spec),
            )
            title_prefix = spec.title.strip()
            vectors = self._embeddings.encode(
                [
                    (f"{title_prefix}\n{chunk.text}" if title_prefix else chunk.text)
                    for chunk in chunks
                ]
            )
            blob_name = self._ids.new("blob") + suffix
            self._blobs.put(tenant_id, blob_name, data)
            try:
                self._repo.save(
                    tenant_id, creator_id, spec, parsed.body, digest, blob_name, chunks, vectors
                )
                self._index.replace(tenant_id, spec.doc_id, 1, chunks)
            except Exception:
                try:
                    self._blobs.remove(tenant_id, blob_name)
                except Exception as cleanup_exc:
                    _LOG.warning("回滚已写入附件失败 (%s): %s", blob_name, cleanup_exc)
                raise
            imported += 1
            chunks_total += len(chunks)
        return ImportResult(imported, chunks_total, purged)
