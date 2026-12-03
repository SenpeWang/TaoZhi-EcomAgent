"""文档数据端口适配器：暴露解析、存储、索引、嵌入与资料仓储。"""
from __future__ import annotations

from typing import Any

from taozhi.domain.interfaces.document_store import DocumentStore, configure_document_store
from taozhi.infrastructure.knowledge import es_index, index_cache, ingest
from taozhi.infrastructure.knowledge.docx_html import render_docx_html
from taozhi.infrastructure.knowledge.embedding import to_vector
from taozhi.infrastructure.knowledge.semantic_cache import get_semantic_cache
from taozhi.infrastructure.knowledge.storage import get_blob_store
from taozhi.infrastructure.persistence import access_repo, admin_repo, document_repo, job_repo
from taozhi.infrastructure.persistence.database import database_connection


class DocumentStoreAdapter(DocumentStore):
    """DocumentStore 的 PostgreSQL/知识基础设施适配器。"""

    def __init__(self) -> None:
        self.index_cache = index_cache
        self.ingest = ingest
        self.es_index = es_index
        self.access = access_repo
        self.admin_repo = admin_repo
        self.document_repo = document_repo
        self.job_repo = job_repo
        self.embedding = type("Embedding", (), {"to_vector": staticmethod(to_vector)})
        self.docx_html = type("DocxHtml", (), {"render_docx_html": staticmethod(render_docx_html)})
        self.semantic_cache = get_semantic_cache
        self.blob_store = get_blob_store()

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        return database_connection()


def configure_default_document_store() -> None:
    """配置默认文档数据端口。"""
    configure_document_store(DocumentStoreAdapter())