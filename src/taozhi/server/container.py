"""组合根：唯一允许构造 infrastructure 适配器并注入 application 服务的位置。"""
from __future__ import annotations

from taozhi.application.documents.import_service import DocumentImportService
from taozhi.config import load_config
from taozhi.infrastructure.knowledge.import_adapters import (
    ElasticLexicalIndex,
    EmbeddingPassageEncoder,
    JobIdGenerator,
    OriginalDocumentParser,
    StorageBlobStore,
)
from taozhi.infrastructure.persistence.document_import_repo import DocumentImportRepository


def build_document_import_service() -> DocumentImportService:
    """构造文档导入服务及其适配器。"""
    cfg = load_config()
    return DocumentImportService(
        repository=DocumentImportRepository(),
        parser=OriginalDocumentParser(),
        embeddings=EmbeddingPassageEncoder(),
        index=ElasticLexicalIndex(),
        blobs=StorageBlobStore(),
        ids=JobIdGenerator(),
        chunk_size=int(cfg.chunk_size),
        chunk_overlap=int(cfg.chunk_overlap),
    )