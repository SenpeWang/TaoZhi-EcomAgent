"""RAG 端口适配器与组合根配置。"""
from __future__ import annotations

from typing import Any
from contextlib import closing

from taozhi.ai.client import LLMClient, ModelTier
from taozhi.config import Config, load_config
from taozhi.domain.interfaces.common import TraceSink
from taozhi.domain.interfaces.model import ModelGateway, ModelUnavailable, UsageRecorder, UsageRecorderFactory
from taozhi.domain.interfaces.rag import (
    HydeSettings,
    RagDataStore,
    RagExecutionStore,
    RagPorts,
    TaskExecutionStore,
    configure_rag_ports,
)
from taozhi.infrastructure.business_gateway import lookup
from taozhi.infrastructure.knowledge.retriever import search_documents
from taozhi.infrastructure.knowledge.semantic_cache import get_semantic_cache
from taozhi.infrastructure.persistence import job_repo
from taozhi.infrastructure.persistence.access_repo import get_tenant_epoch, load_principal, sources_valid
from taozhi.infrastructure.persistence.checkpoints import postgres_checkpointer
from taozhi.infrastructure.persistence.database import database_connection
from taozhi.infrastructure.knowledge.embedding import (
    available as embed_available,
    encode_passages,
    encode_query,
)
from taozhi.infrastructure.persistence.job_repo import (
    count_model_calls,
    insert_model_call,
    lock_running_job,
    update_model_call,
)
from taozhi.observability.tracing import record_diagnostic


class RagExecutionStoreAdapter(RagExecutionStore):
    """RAG 任务执行适配器，复用任务、权限、缓存与检查点实现。"""

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        return database_connection()

    def lock_running_job(self, conn: Any, job_id: str, run_version: int) -> dict[str, Any]:
        """锁定并返回运行中任务。"""
        return job_repo.lock_running_job(conn, job_id, run_version)

    def complete_job(self, conn: Any, **kwargs: Any) -> None:
        """写入任务终态。"""
        job_repo.complete_job(conn, **kwargs)

    def delete_checkpoint_threads(self, conn: Any, patterns: list[str]) -> None:
        """删除检查点线程。"""
        job_repo.delete_checkpoint_threads(conn, patterns)

    def load_principal(self, conn: Any, user_id: str) -> Any:
        """加载主体权限。"""
        return load_principal(conn, user_id)

    def tenant_epoch(self, conn: Any, tenant_id: str) -> int:
        """返回租户权限代际。"""
        return get_tenant_epoch(conn, tenant_id)

    def sources_valid(self, conn: Any, principal: Any, sources: list[dict]) -> bool:
        """校验来源可见性。"""
        return bool(sources_valid(conn, principal, sources))

    def semantic_cache(self) -> Any:
        """返回语义缓存。"""
        return get_semantic_cache()

    def checkpointer(self) -> Any:
        """返回检查点上下文。"""
        return postgres_checkpointer()


class RagDataStoreAdapter(RagDataStore):
    """RAG 检索数据访问适配器，复用现有检索、授权与业务网关实现。"""

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        return database_connection()

    def conversation_question_reference(self, conn: Any, tenant_id: str, owner_id: str,
                                        conversation_id: str, before: Any,
                                        reference_id: str | None = None) -> Any:
        """返回会话中的问题引用。"""
        return job_repo.conversation_question_reference(
            conn, tenant_id, owner_id, conversation_id, before, reference_id,
        )

    def search_documents(self, conn: Any, principal: Any, query: str, limit: int,
                         hyde_vector: Any = None, trace_out: dict | None = None) -> list[dict]:
        """执行混合检索。"""
        return search_documents(conn, principal, query, limit, hyde_vector=hyde_vector, trace_out=trace_out)

    def sources_valid(self, conn: Any, principal: Any, sources: list[dict], external: bool) -> bool:
        """校验来源可见性。"""
        return bool(sources_valid(conn, principal, sources, external=external))

    def lookup(self, principal: Any, kind: str, identifier: str) -> dict:
        """读取业务记录。"""
        return lookup(principal, kind, identifier)


class JobTaskExecutionStore(TaskExecutionStore):
    """任务执行端口适配器，复用现有数据库与 job_repo。"""

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        return database_connection()

    def count_model_calls(self, conn: Any, job_id: str) -> int:
        """返回任务模型调用次数。"""
        return int(count_model_calls(conn, job_id))

    def lock_running_job(self, conn: Any, job_id: str, run_version: int) -> dict[str, Any]:
        """锁定并返回运行中任务。"""
        return lock_running_job(conn, job_id, run_version)

    def insert_model_call(self, conn: Any, tenant_id: str, job_id: str, role: str) -> str | None:
        """插入模型调用占位记录。"""
        return insert_model_call(conn, tenant_id, job_id, role)

    def update_model_call(self, conn: Any, call_id: str, elapsed_ms: int, prompt_tokens: int,
                          completion_tokens: int, outcome: str) -> None:
        """更新模型调用结果。"""
        update_model_call(conn, call_id, elapsed_ms, prompt_tokens, completion_tokens, outcome)


class DiagnosticTraceSink(TraceSink):
    """把端口事件写入现有诊断通道。"""

    def event(self, code: str, status: str, error: BaseException | None = None) -> None:
        """记录诊断事件。"""
        record_diagnostic(code, status, error)


class JobUsageRecorder(UsageRecorder):
    """按任务与事务连接记录模型调用预算与用量。"""

    def __init__(self, conn: Any, tenant_id: str, job_id: str) -> None:
        self._conn = conn
        self._tenant_id = tenant_id
        self._job_id = job_id

    def remaining(self, job_id: str) -> int:
        """返回任务剩余调用次数。"""
        return int(load_config().max_model_calls) - int(count_model_calls(self._conn, job_id))

    def record(self, tenant_id: str, job_id: str, role: str, elapsed_ms: int,
               prompt_tokens: int, completion_tokens: int, outcome: str) -> None:
        """写入模型调用记录。"""
        with self._conn.transaction():
            call_id = insert_model_call(self._conn, tenant_id, job_id, role)
            if call_id is not None:
                update_model_call(self._conn, call_id, elapsed_ms, prompt_tokens, completion_tokens, outcome)


class JobUsageRecorderFactory(UsageRecorderFactory):
    """按任务上下文创建用量记录器。"""

    def for_job(self, conn: Any, principal: Any, job: dict[str, Any]) -> UsageRecorder:
        """返回绑定任务上下文的记录器。"""
        return JobUsageRecorder(conn, principal.tenant_id, job["id"])


class LLMModelGateway(ModelGateway):
    """通过现有 LLMClient 实现模型网关。"""

    def chat(self, messages: list[dict[str, str]], *, tier: str = "fast",
             system: str = "", max_tokens: int | None = None) -> str:
        """调用模型并返回正文。"""
        prompt = messages[-1]["content"] if messages else ""
        try:
            with closing(LLMClient(allow_overseas=False)) as client:
                return client.chat(prompt, tier=ModelTier(tier), system=system,
                                   max_tokens=max_tokens or int(Config.llm_output_cap))
        except Exception as exc:
            raise ModelUnavailable(str(exc)) from exc

    def chat_json(self, messages: list[dict[str, str]], *, schema: Any,
                  tier: str = "fast", system: str = "") -> dict[str, Any]:
        """调用模型并返回结构化 JSON。"""
        prompt = messages[-1]["content"] if messages else ""
        try:
            with closing(LLMClient(allow_overseas=False)) as client:
                return client.chat_json(prompt, schema=schema, tier=ModelTier(tier), system=system)
        except Exception as exc:
            raise ModelUnavailable(str(exc)) from exc


class SimpleEmbeddingEncoder:
    """将嵌入服务适配为应用端口。"""

    def encode(self, texts: list[str]) -> list[list[float]]:
        """返回批量向量。"""
        return self.encode_passages(texts)

    def available(self) -> bool:
        """返回嵌入服务状态。"""
        return bool(embed_available())

    def encode_passages(self, texts: list[str]) -> list[list[float]]:
        """编码段落文本。"""
        from taozhi.domain.interfaces.documents import EmbeddingUnavailable
        if not embed_available():
            raise EmbeddingUnavailable("嵌入服务不可用")
        return [list(map(float, vector)) for vector in encode_passages(texts)]

    def encode_query(self, text: str) -> list[float]:
        """编码查询文本。"""
        from taozhi.domain.interfaces.documents import EmbeddingUnavailable
        if not embed_available():
            raise EmbeddingUnavailable("嵌入服务不可用")
        return [float(value) for value in encode_query(text)[0]]


def build_rag_ports() -> RagPorts:
    """按运行配置构造 RAG 端口集合。"""
    cfg = load_config()
    return RagPorts(
        hyde=HydeSettings(
            enabled=bool(cfg.hyde_enabled),
            max_tokens=int(getattr(cfg, "hyde_max_tokens", getattr(Config, "hyde_max_tokens", 256))),
            passage_chars=int(getattr(cfg, "hyde_passage_chars", getattr(Config, "hyde_passage_chars", 600))),
        ),
        model=LLMModelGateway(),
        embeddings=SimpleEmbeddingEncoder(),
        usage=JobUsageRecorderFactory(),
        trace=DiagnosticTraceSink(),
        tasks=JobTaskExecutionStore(),
        data=RagDataStoreAdapter(),
        execution=RagExecutionStoreAdapter(),
    )


def configure_default_rag_ports() -> None:
    """组合根启动入口：配置生产 RAG 端口。"""
    configure_rag_ports(build_rag_ports())