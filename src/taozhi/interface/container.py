"""组合根：唯一负责构造/装配 infrastructure 适配器与进程运行期端口。"""
from __future__ import annotations


def bootstrap_runtime(*, worker: bool = False) -> None:
    """按进程序型配置端口：接口进程不加载任务执行模块。

    Args:
        worker: 是否配置 Worker/评测所需的 RAG、Research 与 MCP 端口。
    """
    from taozhi.domain import telemetry
    from taozhi.infrastructure.observability import diagnostics, span_attributes, tracing
    from taozhi.infrastructure.persistence.bi_store_adapter import configure_default_bi_store
    from taozhi.infrastructure.persistence.document_store_adapter import configure_default_document_store
    from taozhi.infrastructure.persistence.evaluation_store_adapter import configure_default_evaluation_store
    from taozhi.infrastructure.persistence.guard_store_adapter import configure_default_guard_store
    from taozhi.infrastructure.persistence.services_store_adapter import configure_default_services_store
    from taozhi.infrastructure.persistence.research_store_adapter import configure_default_research_store

    telemetry.configure_telemetry(tracing, diagnostics, span_attributes)
    configure_default_guard_store()
    from taozhi.domain.interfaces.guard import configure_guard_store, get_guard_store
    configure_guard_store(get_guard_store())
    configure_default_bi_store()
    configure_default_document_store()
    configure_default_evaluation_store()
    configure_default_services_store()
    configure_default_research_store()
    if worker:
        from taozhi.infrastructure.mcp.runtime import configure_default_mcp_client
        from taozhi.infrastructure.llm.runtime import configure_default_model_runtime
        from taozhi.infrastructure.memory.interfaces import configure_default_conversation_memory
        from taozhi.infrastructure.rag.adapters import configure_default_rag_ports

        configure_default_rag_ports()
        _configure_agent_session()
        configure_default_conversation_memory()
        configure_default_model_runtime()
        configure_default_mcp_client()


def _configure_agent_session() -> None:
    """把 core AgentSession 适配到领域会话接口。"""
    from taozhi.application.agent.session import AgentSession
    from taozhi.domain.interfaces.agent import AgentSessionPort, configure_agent_session_factory

    class _Factory:
        """AgentSession 工厂适配器。"""

        def create(self, *, conversation_id: str, tenant_id: str = "default") -> AgentSessionPort:
            """创建会话。"""
            return AgentSession(conversation_id=conversation_id, tenant_id=tenant_id)

    configure_agent_session_factory(_Factory())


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