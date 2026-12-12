"""文档导入应用服务：只依赖 ports，不直接访问数据库/存储/嵌入/ES。"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from taozhi.domain.interfaces.common import IdGenerator
from taozhi.domain.interfaces.documents import (
    BlobStore,
    ChunkSpec,
    DocumentParser,
    DocumentRepository,
    DocumentSpec,
    EmbeddingEncoder,
    LexicalIndex,
)
from taozhi.domain.ranking import split_document_chunks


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

    def __init__(self, repository: DocumentRepository, parser: DocumentParser,
                 embeddings: EmbeddingEncoder, index: LexicalIndex,
                 blobs: BlobStore, ids: IdGenerator, chunk_max_tokens: int,
                 chunk_overlap_tokens: int) -> None:
        self._repo = repository
        self._parser = parser
        self._embeddings = embeddings
        self._index = index
        self._blobs = blobs
        self._ids = ids
        self._chunk_max_tokens = chunk_max_tokens
        self._chunk_overlap_tokens = chunk_overlap_tokens

    def import_documents(self, tenant_code: str, documents: list[tuple[DocumentSpec, bytes]],
                         purge: bool = False) -> ImportResult:
        """导入一批文档；可选先清理旧业务文档。"""
        tenant_id = self._repo.resolve_tenant(tenant_code)
        creator_id = self._repo.admin_creator(tenant_id)
        purged = self._repo.purge_business_documents(tenant_id) if purge else 0
        imported = chunks_total = 0
        for spec, data in documents:
            parsed = self._parser.parse(data, spec.mime_type)
            if not parsed.body.strip():
                raise ValueError(f"{spec.code} 解析正文为空")
            digest = hashlib.sha256(parsed.body.encode("utf-8")).hexdigest()
            suffix = ".pdf" if spec.mime_type == "application/pdf" else ".docx"
            blob_name = self._ids.new("blob") + suffix
            self._blobs.put(tenant_id, blob_name, data)
            raw_chunks = split_document_chunks(
                parsed.pages,
                spec.doc_id,
                1,
                max_tokens=self._chunk_max_tokens,
                overlap_tokens=self._chunk_overlap_tokens,
                context_header=_context_header(spec),
            )
            chunks = [ChunkSpec(chunk["id"], chunk["ordinal"], chunk["page"], chunk["text"])
                      for chunk in raw_chunks]
            title_prefix = spec.title.strip()
            vectors = self._embeddings.encode(
                [(f"{title_prefix}\n{chunk.text}" if title_prefix else chunk.text) for chunk in chunks]
            )
            self._repo.save(tenant_id, creator_id, spec, parsed.body, digest, blob_name, chunks, vectors)
            self._index.replace(tenant_id, spec.doc_id, 1, chunks)
            imported += 1
            chunks_total += len(chunks)
        return ImportResult(imported, chunks_total, purged)
