"""组合根：唯一负责构造/装配 infrastructure 适配器与进程运行期端口。"""

from __future__ import annotations

import logging
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

_LOG = logging.getLogger(__name__)

_bootstrapped = False
_bootstrapped_worker = False


class _Lazy:
    """延迟构造对象属性，避免 API 启动加载执行模块。"""

    def __init__(self, factory: Callable[[], Any]) -> None:
        self._factory = factory

    def __getattr__(self, name: str) -> Any:
        return getattr(self._factory(), name)


def bootstrap_runtime(*, worker: bool = False) -> None:
    """按进程序型配置端口：接口进程不加载任务执行模块。

    Args:
        worker: 是否配置 Worker/评测所需的 RAG、Research 与 MCP 端口。
    """
    global _bootstrapped, _bootstrapped_worker
    if _bootstrapped and (not worker or _bootstrapped_worker):
        return
    from taozhi.domain import telemetry
    from taozhi.domain.interfaces.ports import (
        configure_bi_store,
        configure_document_store,
        configure_evaluation_store,
        configure_research_store,
        configure_services_store,
    )
    from taozhi.infrastructure.knowledge import es_index, index_cache, ingest
    from taozhi.infrastructure.knowledge.docx_html import render_docx_html
    from taozhi.infrastructure.knowledge.embedding import (
        available as embedding_available,
        to_vector,
    )
    from taozhi.infrastructure.knowledge.semantic_cache import get_semantic_cache
    from taozhi.infrastructure.knowledge.storage import get_blob_store
    from taozhi.infrastructure.observability import diagnostics, span_attributes, tracing
    from taozhi.infrastructure.persistence import (
        access_repo,
        admin_repo,
        auth_repo,
        bi_repo,
        database,
        document_repo,
        eval_dataset_repo,
        eval_profile_repo,
        eval_run_repo,
        job_repo,
        knowledge_ops_repo,
        metric_execution,
        research_task_repo,
        trace_repo,
    )
    from taozhi.infrastructure.persistence.evaluation_center_repo import EvaluationCenterRepository
    from taozhi.infrastructure.persistence.research_host_repo import ResearchHostRepository

    if not _bootstrapped:

        def _namespace(**attributes: Any) -> SimpleNamespace:
            """构造显式 store 命名空间，只暴露各域声明的仓储与端口。"""
            return SimpleNamespace(connection=database.database_connection, **attributes)

        def _research_checkpointer() -> Any:
            """延迟加载 Postgres 检查点，避免接口进程引入执行依赖。"""
            from taozhi.infrastructure.persistence.checkpoints import postgres_checkpointer

            return postgres_checkpointer()

        def _configure_default_services_store() -> None:
            """配置默认服务层数据端口。"""
            configure_services_store(
                _namespace(
                    access=access_repo,
                    admin_repo=admin_repo,
                    auth_repo=auth_repo,
                    document_repo=document_repo,
                    job_repo=job_repo,
                    knowledge_ops_repo=knowledge_ops_repo,
                    research_task_repo=research_task_repo,
                    trace_repo=trace_repo,
                    es_index=es_index,
                    semantic_cache=get_semantic_cache,
                    embedding=SimpleNamespace(available=embedding_available),
                    blob_store=get_blob_store(),
                    business_gateway=_Lazy(
                        lambda: SimpleNamespace(
                            lookup=__import__(
                                "taozhi.infrastructure.business_gateway", fromlist=["lookup"]
                            ).lookup
                        )
                    ),
                    retriever=_Lazy(
                        lambda: SimpleNamespace(
                            search_documents=__import__(
                                "taozhi.infrastructure.knowledge.retriever",
                                fromlist=["search_documents"],
                            ).search_documents
                        )
                    ),
                )
            )

        def _configure_default_document_store() -> None:
            """配置默认文档数据端口。"""
            configure_document_store(
                _namespace(
                    access=access_repo,
                    admin_repo=admin_repo,
                    document_repo=document_repo,
                    job_repo=job_repo,
                    ingest=ingest,
                    index_cache=index_cache,
                    es_index=es_index,
                    blob_store=get_blob_store(),
                    semantic_cache=get_semantic_cache,
                    embedding=SimpleNamespace(to_vector=to_vector),
                    docx_html=SimpleNamespace(render_docx_html=render_docx_html),
                )
            )

        def _configure_default_bi_store() -> None:
            """配置默认 BI 数据端口。"""
            configure_bi_store(
                _namespace(
                    access=access_repo,
                    bi_repo=bi_repo,
                    metric_execution=metric_execution,
                    job_repo=job_repo,
                )
            )

        def _configure_default_evaluation_store() -> None:
            """配置默认评测数据端口。"""
            configure_evaluation_store(
                _namespace(
                    access=access_repo,
                    eval_dataset_repo=eval_dataset_repo,
                    eval_run_repo=eval_run_repo,
                    eval_profile_repo=eval_profile_repo,
                    job_repo=job_repo,
                    blob_store=get_blob_store(),
                    evaluation_center=EvaluationCenterRepository(),
                )
            )

        def _configure_default_research_store() -> None:
            """配置默认调研数据端口。"""
            configure_research_store(
                _namespace(
                    access=access_repo,
                    job_repo=job_repo,
                    research_task_repo=research_task_repo,
                    research_host=ResearchHostRepository(),
                    checkpointer=_research_checkpointer,
                )
            )

        telemetry.configure_telemetry(tracing, diagnostics, span_attributes)
        from taozhi.application.common.guard import configure_guard_store

        configure_guard_store(
            _namespace(
                get_job_by_id=job_repo.get_job_by_id,
                update_job_stage=job_repo.update_job_stage,
                load_principal=access_repo.load_principal,
                sources_valid=access_repo.sources_valid,
            )
        )
        _configure_default_bi_store()
        _configure_default_document_store()
        _configure_default_evaluation_store()
        _configure_default_services_store()
        _configure_default_research_store()
        _bootstrapped = True
    if worker and not _bootstrapped_worker:
        from taozhi.application.common.worker_runtime import configure_worker_runtime
        from taozhi.infrastructure import task_queue
        from taozhi.infrastructure.observability.span_writer import flush_spans
        from taozhi.infrastructure.observability.tracing import (
            job_trace,
            record_diagnostic,
            setup_tracing,
        )

        def _renew_lease(job: dict, worker_id: str, lease_seconds: int) -> None:
            """续约任务租约。"""
            with database.database_connection() as conn:
                job_repo.renew_lease_once(
                    conn, job["id"], job["run_version"], worker_id, lease_seconds
                )

        def _heartbeat(worker_id: str) -> None:
            """上报 Worker 心跳。"""
            with database.database_connection() as conn:
                job_repo.touch_worker_heartbeat(conn, worker_id, prune=True)

        def _fail_job(job: dict, status: str, message: str) -> None:
            """在单一事务内锁定任务并写入失败/取消终态。"""
            with database.database_connection() as conn:
                row = job_repo.get_job_by_id(conn, job["id"], for_update=True)
                if not row or row["state"] != "running" or row["run_version"] != job["run_version"]:
                    return
                effective_status = (
                    "cancelled"
                    if (status == "cancelled" or row.get("cancel_requested"))
                    else status
                )
                job_repo.mark_job_failed_or_cancelled(conn, job, effective_status, message)
                if job["kind"] == "ingest":
                    document_repo.mark_document_ingest_failed(
                        conn, job["payload"]["document_id"], job["payload"]["version"], message
                    )

        configure_worker_runtime(
            SimpleNamespace(
                renew_lease=_renew_lease,
                heartbeat=_heartbeat,
                fail_job=_fail_job,
                claim_next_job=job_repo.claim_next_job,
                expire_stale_reviews=job_repo.expire_stale_reviews,
                setup_tracing=setup_tracing,
                job_trace=job_trace,
                record_diagnostic=record_diagnostic,
                flush_spans=lambda: flush_spans(timeout=5.0),
                close_pools=database.close_pools,
                relay_loop=task_queue.relay_loop,
                consume_forever=task_queue.consume_forever,
            )
        )
        from taozhi.infrastructure.ai.runtime import configure_default_model_runtime
        from taozhi.infrastructure.mcp.runtime import configure_default_mcp_client
        from taozhi.infrastructure.memory.interfaces import configure_default_conversation_memory
        from taozhi.infrastructure.rag.adapters import configure_default_rag_ports

        configure_default_rag_ports()
        _configure_agent_session()
        configure_default_conversation_memory()
        configure_default_model_runtime()
        configure_default_mcp_client()
        _bootstrapped_worker = True


def _configure_agent_session() -> None:
    """把 AgentSession 适配到应用会话接口。"""
    from types import SimpleNamespace

    from taozhi.application.agent.interfaces import (
        AgentSessionPort,
        configure_agent_session_factory,
    )
    from taozhi.application.agent.session import AgentSession
    from taozhi.domain.interfaces.memory import get_conversation_memory

    def create(*, conversation_id: str, tenant_id: str = "default") -> AgentSessionPort:
        """创建带租户记忆的会话。"""
        return AgentSession(
            conversation_id=conversation_id,
            tenant_id=tenant_id,
            memory=get_conversation_memory().store(tenant_id=tenant_id),
        )

    configure_agent_session_factory(SimpleNamespace(create=create))


def shutdown_runtime() -> None:
    """优雅停机时刷新已采集 Span 并关闭数据库连接池。"""
    try:
        from taozhi.infrastructure.observability.span_writer import flush_spans

        flush_spans()
    except Exception as exc:
        _LOG.warning("停机刷新可观测 Span 失败（%s）", type(exc).__name__)
    try:
        from taozhi.infrastructure.persistence import database

        database.close_pools()
    except Exception as exc:
        _LOG.warning("停机关闭数据库连接池失败（%s）", type(exc).__name__)


def build_document_import_service():
    """构造文档导入服务及其适配器。

    Returns:
        已注入全部端口的文档导入应用服务。
    """
    from taozhi.application.documents.import_service import DocumentImportService
    from taozhi.config import load_config
    from taozhi.infrastructure.knowledge.chunker import StructureAwareChunker
    from taozhi.infrastructure.knowledge.import_adapters import (
        ElasticLexicalIndex,
        EmbeddingPassageEncoder,
        JobIdGenerator,
        OriginalDocumentParser,
        StorageBlobStore,
    )
    from taozhi.infrastructure.persistence.document_import_repo import DocumentImportRepository

    cfg = load_config()
    return DocumentImportService(
        repository=DocumentImportRepository(),
        parser=OriginalDocumentParser(),
        embeddings=EmbeddingPassageEncoder(),
        index=ElasticLexicalIndex(),
        blobs=StorageBlobStore(),
        ids=JobIdGenerator(),
        chunker=StructureAwareChunker(),
        chunk_max_tokens=int(cfg.chunk_max_tokens),
        chunk_overlap_tokens=int(cfg.chunk_overlap_tokens),
    )
