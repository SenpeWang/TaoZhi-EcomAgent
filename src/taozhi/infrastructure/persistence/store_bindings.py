"""Store composition bindings: 任务/资料/指标/守卫/评测/调研的组合根端口。"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Callable

from taozhi.domain.interfaces.bi import configure_bi_store
from taozhi.domain.interfaces.document_store import configure_document_store
from taozhi.domain.interfaces.evaluation_store import configure_evaluation_store
from taozhi.domain.interfaces.research import configure_research_store
from taozhi.domain.interfaces.services import configure_services_store
from taozhi.infrastructure.knowledge import es_index, index_cache, ingest
from taozhi.infrastructure.knowledge.docx_html import render_docx_html
from taozhi.infrastructure.knowledge.embedding import available as embedding_available, to_vector
from taozhi.infrastructure.knowledge.semantic_cache import get_semantic_cache
from taozhi.infrastructure.knowledge.storage import get_blob_store
from taozhi.infrastructure.persistence import (
    access_repo,
    admin_repo,
    bi_repo,
    database,
    document_repo,
    evaluation_repo,
    job_repo,
    metric_execution,
    research_task_repo,
    trace_repo,
)
from taozhi.infrastructure.persistence.database import database_connection


class _Lazy:
    """延迟构造对象属性，避免 API 启动加载执行模块。"""

    def __init__(self, factory: Callable[[], Any]) -> None:
        self._factory = factory

    def __getattr__(self, name: str) -> Any:
        return getattr(self._factory(), name)


def _bind(*modules: Any, **extra: Any) -> SimpleNamespace:
    """把模块能力绑定为只读命名空间，方法签名与仓储函数一致。"""
    namespace = SimpleNamespace(connection=database_connection, **extra)
    for module in modules:
        setattr(namespace, module.__name__.rsplit(".", 1)[-1], module)
        for name, value in vars(module).items():
            if callable(value) and not name.startswith("_") and not hasattr(namespace, name):
                setattr(namespace, name, value)
    return namespace


def configure_default_services_store() -> None:
    """配置默认服务层数据端口。"""
    configure_services_store(_bind(
        access_repo, admin_repo, database, document_repo, evaluation_repo, job_repo, research_task_repo, trace_repo,
        access=access_repo,
        access_repo=access_repo,
        es_index=es_index,
        embedding=SimpleNamespace(available=embedding_available),
        semantic_cache=get_semantic_cache,
        blob_store=get_blob_store(),
        business_gateway=_Lazy(lambda: SimpleNamespace(lookup=__import__(
            "taozhi.infrastructure.business_gateway", fromlist=["lookup"]).lookup)),
        retriever=_Lazy(lambda: SimpleNamespace(search_documents=__import__(
            "taozhi.infrastructure.knowledge.retriever", fromlist=["search_documents"]).search_documents)),
    ))


def configure_default_document_store() -> None:
    """配置默认文档数据端口。"""
    configure_document_store(_bind(
        access_repo, admin_repo, document_repo, job_repo, ingest, index_cache,
        access=access_repo,
        es_index=es_index,
        embedding=SimpleNamespace(to_vector=to_vector),
        blob_store=get_blob_store(),
        semantic_cache=get_semantic_cache,
        docx_html=SimpleNamespace(render_docx_html=render_docx_html),
    ))


def configure_default_bi_store() -> None:
    """配置默认 BI 数据端口。"""
    configure_bi_store(_bind(bi_repo, metric_execution, access_repo, job_repo, access=access_repo))


def guard_binding() -> Any:
    """返回任务守卫数据端口绑定。"""
    return _bind(job_repo, access_repo, access=access_repo)


def configure_default_evaluation_store() -> None:
    """配置默认评测数据端口。"""
    configure_evaluation_store(_bind(evaluation_repo, job_repo, access=access_repo))


def _research_checkpointer() -> Any:
    """延迟加载 Postgres 检查点，避免接口进程引入执行依赖。"""
    from taozhi.infrastructure.persistence.checkpoints import postgres_checkpointer
    return postgres_checkpointer()


def configure_default_research_store() -> None:
    """配置默认调研数据端口。"""
    configure_research_store(_bind(
        access_repo, job_repo, research_task_repo,
        access=access_repo,
        checkpointer=_research_checkpointer,
    ))