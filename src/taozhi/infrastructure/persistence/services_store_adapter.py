"""服务层数据端口适配器：显式暴露现有仓储、访问控制、存储与检索对象。"""
from __future__ import annotations

from typing import Any

from types import SimpleNamespace

from taozhi.domain.interfaces.services import ServicesStore, configure_services_store
from taozhi.infrastructure.knowledge import es_index
from taozhi.infrastructure.knowledge.embedding import available as embedding_available
from taozhi.infrastructure.knowledge.semantic_cache import get_semantic_cache
from taozhi.infrastructure.knowledge.storage import get_blob_store
from taozhi.infrastructure.persistence import (
    access_repo,
    admin_repo,
    document_repo,
    evaluation_repo,
    job_repo,
    research_task_repo,
    trace_repo,
)
from taozhi.infrastructure.persistence.database import database_connection


class ServicesStoreAdapter(ServicesStore):
    """服务层粗粒度数据端口适配器。"""

    def __init__(self) -> None:
        self.admin_repo = admin_repo
        self.document_repo = document_repo
        self.job_repo = job_repo
        self.evaluation_repo = evaluation_repo
        self.research_task_repo = research_task_repo
        self.trace_repo = trace_repo
        self.access = access_repo
        self.es_index = es_index
        self.embedding = type("Embedding", (), {"available": staticmethod(embedding_available)})
        self.semantic_cache = get_semantic_cache
        self.blob_store = get_blob_store()

    @property
    def business_gateway(self) -> Any:
        """延迟加载业务网关，避免 HTTP 启动装配引入执行模块。"""
        from taozhi.infrastructure.business_gateway import lookup
        return SimpleNamespace(lookup=lookup)

    @property
    def retriever(self) -> Any:
        """延迟加载知识检索器。"""
        from taozhi.infrastructure.knowledge.retriever import search_documents
        return SimpleNamespace(search_documents=search_documents)

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        return database_connection()


def configure_default_services_store() -> None:
    """配置默认服务层数据端口。"""
    configure_services_store(ServicesStoreAdapter())