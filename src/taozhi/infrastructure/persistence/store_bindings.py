"""Store composition bindings: 任务/资料/指标/守卫/评测/调研的组合根端口。"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Callable

from taozhi.domain.interfaces.ports import (
    configure_bi_store, configure_document_store, configure_evaluation_store,
    configure_research_store, configure_services_store,
)
from taozhi.infrastructure.knowledge import es_index, index_cache, ingest
from taozhi.infrastructure.knowledge.docx_html import render_docx_html
from taozhi.infrastructure.knowledge.embedding import available as embedding_available, to_vector
from taozhi.infrastructure.knowledge.semantic_cache import get_semantic_cache
from taozhi.infrastructure.knowledge.storage import get_blob_store
from taozhi.infrastructure.persistence import (
    access_repo, admin_repo, bi_repo, database, document_repo, evaluation_repo,
    job_repo, metric_execution, research_task_repo, trace_repo,
)


class _Lazy:
    """延迟构造对象属性，避免 API 启动加载执行模块。"""
    def __init__(self, factory: Callable[[], Any]) -> None:
        self._factory = factory
    def __getattr__(self, name: str) -> Any:
        return getattr(self._factory(), name)

_FLAT = {
    "connection": database.database_connection,
    "fetch_one": database.fetch_one,
    "append_steering_to_job": job_repo.append_steering_to_job,
    "complete_job": job_repo.complete_job,
    "delete_research_conversation_records": job_repo.delete_research_conversation_records,
    "get_job": job_repo.get_job,
    "get_job_by_id": job_repo.get_job_by_id,
    "list_research_conversation_summaries": job_repo.list_research_conversation_summaries,
    "list_research_conversation_turns": job_repo.list_research_conversation_turns,
    "lock_running_job": job_repo.lock_running_job,
    "present_job": job_repo.present_job,
    "record_research_model_call": job_repo.record_research_model_call,
    "update_job_stage": job_repo.update_job_stage,
    "audit": access_repo.audit,
    "sources_valid": access_repo.sources_valid,
    "batch_sources_validity": access_repo.batch_sources_validity,
    "can_read_metric": access_repo.can_read_metric,
    "load_principal": access_repo.load_principal,
    "execute_metric": metric_execution.execute_metric,
    "jsonable_rows": metric_execution.jsonable_rows,
    "list_metrics": metric_execution.list_metrics,
    "list_published_metrics": bi_repo.list_published_metrics,
    "get_published_metric_by_id": bi_repo.get_published_metric_by_id,
    "load_bi_dimensions": bi_repo.load_bi_dimensions,
    "get_latest_order_at": bi_repo.get_latest_order_at,
    "get_published_metric_by_key": bi_repo.get_published_metric_by_key,
    "list_ask_jobs": job_repo.list_ask_jobs,
    "dataset_row": evaluation_repo.dataset_row,
    "dataset_snapshot_row": evaluation_repo.dataset_snapshot_row,
    "dataset_snapshot_cases": evaluation_repo.dataset_snapshot_cases,
}

def _namespace(**attributes: Any) -> SimpleNamespace:
    """构造显式 store 命名空间，不再反射扫描模块成员。"""
    return SimpleNamespace(**_FLAT, **attributes)

def configure_default_services_store() -> None:
    """配置默认服务层数据端口。"""
    configure_services_store(_namespace(
        access=access_repo, admin_repo=admin_repo, document_repo=document_repo,
        evaluation_repo=evaluation_repo, job_repo=job_repo, research_task_repo=research_task_repo,
        trace_repo=trace_repo, es_index=es_index, semantic_cache=get_semantic_cache,
        embedding=SimpleNamespace(available=embedding_available), blob_store=get_blob_store(),
        business_gateway=_Lazy(lambda: SimpleNamespace(lookup=__import__(
            "taozhi.infrastructure.business_gateway", fromlist=["lookup"]).lookup)),
        retriever=_Lazy(lambda: SimpleNamespace(search_documents=__import__(
            "taozhi.infrastructure.knowledge.retriever", fromlist=["search_documents"]).search_documents)),
    ))

def configure_default_document_store() -> None:
    """配置默认文档数据端口。"""
    configure_document_store(_namespace(
        access=access_repo, admin_repo=admin_repo, document_repo=document_repo, job_repo=job_repo,
        ingest=ingest, index_cache=index_cache, es_index=es_index, blob_store=get_blob_store(),
        semantic_cache=get_semantic_cache, embedding=SimpleNamespace(to_vector=to_vector),
        docx_html=SimpleNamespace(render_docx_html=render_docx_html),
    ))

def configure_default_bi_store() -> None:
    """配置默认 BI 数据端口。"""
    configure_bi_store(_namespace(
        access=access_repo, bi_repo=bi_repo, metric_execution=metric_execution, job_repo=job_repo,
    ))

def guard_binding() -> Any:
    """返回任务守卫数据端口绑定。"""
    return _namespace(access=access_repo, job_repo=job_repo)

def configure_default_evaluation_store() -> None:
    """配置默认评测数据端口。"""
    configure_evaluation_store(_namespace(
        access=access_repo, evaluation_repo=evaluation_repo, job_repo=job_repo,
    ))

def _research_checkpointer() -> Any:
    """延迟加载 Postgres 检查点，避免接口进程引入执行依赖。"""
    from taozhi.infrastructure.persistence.checkpoints import postgres_checkpointer
    return postgres_checkpointer()

def configure_default_research_store() -> None:
    """配置默认调研数据端口。"""
    configure_research_store(_namespace(
        access=access_repo, job_repo=job_repo, research_task_repo=research_task_repo,
        checkpointer=_research_checkpointer,
    ))
