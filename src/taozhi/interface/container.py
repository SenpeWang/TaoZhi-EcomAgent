"""组合根：唯一负责构造/装配 infrastructure 适配器与进程运行期端口。"""
from __future__ import annotations

_bootstrapped = False
_bootstrapped_worker = False


def bootstrap_runtime(*, worker: bool = False) -> None:
    """按进程序型配置端口：接口进程不加载任务执行模块。

    Args:
        worker: 是否配置 Worker/评测所需的 RAG、Research 与 MCP 端口。
    """
    global _bootstrapped, _bootstrapped_worker
    if _bootstrapped and (not worker or _bootstrapped_worker):
        return
    from taozhi.domain import telemetry
    from taozhi.infrastructure.observability import diagnostics, span_attributes, tracing
    from taozhi.infrastructure.persistence.store_bindings import (
        guard_binding,
        configure_default_bi_store,
        configure_default_document_store,
        configure_default_evaluation_store,
        configure_default_research_store,
        configure_default_services_store,
    )

    if not _bootstrapped:
        telemetry.configure_telemetry(tracing, diagnostics, span_attributes)
        from taozhi.application.common.guard import configure_guard_store
        configure_guard_store(guard_binding())
        configure_default_bi_store()
        configure_default_document_store()
        configure_default_evaluation_store()
        configure_default_services_store()
        configure_default_research_store()
        _bootstrapped = True
    if worker and not _bootstrapped_worker:
        from taozhi.application.common.worker_runtime import configure_worker_runtime
        from taozhi.infrastructure.worker_runtime import build_worker_runtime

        configure_worker_runtime(build_worker_runtime())
        from taozhi.infrastructure.mcp.runtime import configure_default_mcp_client
        from taozhi.infrastructure.llm.runtime import configure_default_model_runtime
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

    from taozhi.application.agent.interfaces import AgentSessionPort, configure_agent_session_factory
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


def build_document_import_service():
    """构造文档导入服务及其适配器。

    Returns:
        已注入全部端口的文档导入应用服务。
    """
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