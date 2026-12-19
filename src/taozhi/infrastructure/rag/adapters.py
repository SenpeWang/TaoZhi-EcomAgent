"""RAG 端口适配器与组合根配置。"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from typing import Any

from openinference.semconv.trace import SpanAttributes

from taozhi import config as taozhi_config
from taozhi.domain.ai.json_parse import parse_model_json
from taozhi.domain.ai.types import AssistantMessage, Context, SystemMessage, UserMessage
from taozhi.domain.interfaces.common import TraceSink
from taozhi.domain.interfaces.model import ModelGateway, ModelUnavailable
from taozhi.domain.interfaces.ports import get_services_store
from taozhi.domain.interfaces.rag import (
    HydeSettings,
    RagDataStore,
    RagExecutionStore,
    RagPorts,
    TaskExecutionStore,
    configure_rag_ports,
)
from taozhi.domain.observability import get_active_usage
from taozhi.domain.rag_strategies import (
    DEFAULT_ANSWER_VERIFIER,
    DEFAULT_CITATION_COMPACTOR,
    DEFAULT_EVIDENCE_COMPRESSOR,
)
from taozhi.infrastructure.ai.runtime import (
    record_llm_span,
    resolve_default_model,
    tier_name,
)
from taozhi.infrastructure.knowledge.import_adapters import EmbeddingPassageEncoder
from taozhi.infrastructure.knowledge.retriever import search_documents, search_documents_multi
from taozhi.infrastructure.knowledge.semantic_cache import get_semantic_cache
from taozhi.infrastructure.observability.tracing import node_span, record_diagnostic
from taozhi.infrastructure.persistence import job_repo
from taozhi.infrastructure.persistence.access_repo import (
    get_tenant_epoch,
    load_principal,
    sources_valid,
)
from taozhi.infrastructure.persistence.checkpoints import postgres_checkpointer
from taozhi.infrastructure.persistence.database import database_connection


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

    def conversation_question_reference(
        self,
        conn: Any,
        tenant_id: str,
        owner_id: str,
        conversation_id: str,
        before: Any,
        reference_id: str | None = None,
    ) -> Any:
        """返回会话中的问题引用。"""
        return job_repo.conversation_question_reference(
            conn,
            tenant_id,
            owner_id,
            conversation_id,
            before,
            reference_id,
        )

    def search_documents(
        self,
        conn: Any,
        principal: Any,
        query: str,
        limit: int,
        hyde_vector: Any = None,
        trace_out: dict | None = None,
        preferred_titles: list[str] | None = None,
        metadata_filters: dict | None = None,
    ) -> list[dict]:
        """执行混合检索。"""
        return search_documents(
            conn,
            principal,
            query,
            limit,
            hyde_vector=hyde_vector,
            trace_out=trace_out,
            preferred_titles=preferred_titles,
            metadata_filters=metadata_filters,
        )

    def search_documents_multi(
        self,
        conn: Any,
        principal: Any,
        queries: list[str],
        limit: int,
        preferred_titles: list[str] | None = None,
        hyde_vector: Any = None,
        trace_out: dict | None = None,
        metadata_filters: dict | None = None,
    ) -> list[dict]:
        """对多子查询执行检索与跨查询融合排序。"""
        return search_documents_multi(
            conn,
            principal,
            queries,
            limit,
            preferred_titles=preferred_titles,
            hyde_vector=hyde_vector,
            trace_out=trace_out,
            metadata_filters=metadata_filters,
        )

    def sources_valid(self, conn: Any, principal: Any, sources: list[dict], external: bool) -> bool:
        """校验来源可见性。"""
        return bool(sources_valid(conn, principal, sources, external=external))


class JobTaskExecutionStore(TaskExecutionStore):
    """任务执行端口适配器，复用现有数据库与 job_repo。"""

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        return database_connection()

    def count_model_calls(self, conn: Any, job_id: str) -> int:
        """返回任务模型调用次数。"""
        return int(job_repo.count_model_calls(conn, job_id))

    def lock_running_job(self, conn: Any, job_id: str, run_version: int) -> dict[str, Any]:
        """锁定并返回运行中任务。"""
        return job_repo.lock_running_job(conn, job_id, run_version)

    def insert_model_call(self, conn: Any, tenant_id: str, job_id: str, role: str) -> str | None:
        """插入模型调用占位记录。"""
        return job_repo.insert_model_call(conn, tenant_id, job_id, role)

    def update_model_call(
        self,
        conn: Any,
        call_id: str,
        elapsed_ms: int,
        prompt_tokens: int,
        completion_tokens: int,
        outcome: str,
    ) -> None:
        """更新模型调用结果。"""
        job_repo.update_model_call(
            conn, call_id, elapsed_ms, prompt_tokens, completion_tokens, outcome
        )


class DiagnosticTraceSink(TraceSink):
    """把端口事件写入现有诊断通道。"""

    def event(self, code: str, status: str, error: BaseException | None = None) -> None:
        """记录诊断事件。"""
        record_diagnostic(code, status, error)


class LLMModelGateway(ModelGateway):
    """通过 AI 层 Models 实现线程安全的流式/结构化模型网关。"""

    def __init__(self, models: Any | None = None, *, settings: Any | None = None) -> None:
        """保存注入依赖；未注入时按当前配置与档位动态解析并随配置变化刷新。"""
        self._lock = threading.Lock()
        self._injected = models is not None
        self._models = models
        self._model = None
        self._explicit_settings = settings
        self._cached_settings: Any = None
        self._tier_cache: dict[str, tuple[Any, Any]] = {}
        if models is not None:
            try:
                self._model = models.get_model("taozhi", "default")
            except Exception:
                candidates = models.list_models()
                self._model = candidates[0] if candidates else None

    def _resolve(self, tier: str = "fast") -> tuple[Any, Any]:
        """线程安全解析当前模型注册表与档位对应的模型。"""
        with self._lock:
            if self._injected:
                if self._model is None:
                    raise ModelUnavailable("模型注册表未配置可用模型")
                return self._models, self._model
            current_settings = self._explicit_settings or taozhi_config.get_settings()
            if self._cached_settings is not current_settings:
                self._tier_cache.clear()
                self._cached_settings = current_settings
            key = tier_name(tier)
            cached = self._tier_cache.get(key)
            if cached is not None:
                return cached
            models, model = resolve_default_model(current_settings, allow_overseas=False, tier=key)
            self._tier_cache[key] = (models, model)
            return models, model

    @staticmethod
    def _to_messages(messages: list[dict[str, str]]) -> tuple[Any, ...]:
        """保留对话消息角色（system / assistant / user）。"""
        converted = []
        for item in messages:
            role = str(item.get("role") or "user").lower()
            content = str(item.get("content") or "")
            if role == "system":
                converted.append(SystemMessage(content=content))
            elif role == "assistant":
                converted.append(AssistantMessage(content=content))
            else:
                converted.append(UserMessage(content=content))
        return tuple(converted)

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        tier: str = "fast",
        system: str = "",
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> str:
        """调用模型并返回正文。"""
        models, model = self._resolve(tier=tier)
        context = Context(
            system_prompt=system,
            messages=self._to_messages(messages),
            max_tokens=max_tokens,
            allow_overseas=False,
            response_format=response_format,
        )
        started = time.monotonic()
        tier_label = tier_name(tier)
        with node_span("llm.chat", "LLM", {SpanAttributes.LLM_MODEL_NAME: model.id}) as span:
            result = models.complete(model, context)
            failed = result.stop_reason == "error"
            record_llm_span(
                span,
                tier=tier_label,
                elapsed_seconds=time.monotonic() - started,
                usage=result.usage,
                failed=failed,
                failover=bool(getattr(result, "failover", False)),
            )
        if failed:
            raise ModelUnavailable(result.error or "模型调用失败")
        return result.content

    def chat_stream(
        self,
        messages: list[dict[str, str]],
        *,
        tier: str = "fast",
        system: str = "",
        max_tokens: int | None = None,
    ) -> Iterator[str]:
        """以流式增量产出模型文本片段，供真流式答案合成使用。"""
        models, model = self._resolve(tier=tier)
        context = Context(
            system_prompt=system,
            messages=self._to_messages(messages),
            max_tokens=max_tokens,
            allow_overseas=False,
        )
        started = time.monotonic()
        tier_label = tier_name(tier)
        usage = None
        failover = False
        failed = False
        with node_span("llm.chat", "LLM", {SpanAttributes.LLM_MODEL_NAME: model.id}) as span:
            try:
                for event in models.stream(model, context):
                    if event.type == "text_delta" and event.delta:
                        yield event.delta
                    elif event.type == "error":
                        failed = True
                        raise ModelUnavailable(event.error or "模型流调用失败")
                    elif event.type == "done":
                        usage = event.usage or usage
                        failover = bool(getattr(event, "failover", False))
                        if event.error:
                            failed = True
                            raise ModelUnavailable(event.error)
            except Exception:
                failed = True
                raise
            finally:
                record_llm_span(
                    span,
                    tier=tier_label,
                    elapsed_seconds=time.monotonic() - started,
                    usage=usage,
                    failed=failed,
                    failover=failover,
                )

    def chat_json(
        self,
        messages: list[dict[str, str]],
        *,
        schema: Any,
        tier: str = "fast",
        system: str = "",
        max_tokens: int = 2048,
    ) -> dict[str, Any]:
        """启用 JSON Mode 并带校验错误自纠重试的结构化输出调用。"""
        schema_text = ""
        if schema is not None and hasattr(schema, "model_json_schema"):
            schema_text = json.dumps(schema.model_json_schema(), ensure_ascii=False)
        guidance = (
            f"{system}\n\n只输出严格 JSON，字段结构：{schema_text}" if schema_text else system
        )
        history = list(messages)
        last_error: Exception | None = None
        for attempt in range(2):
            raw = self.chat(
                history,
                tier=tier,
                system=guidance,
                max_tokens=max_tokens,
                response_format={"type": "json_object"},
            )
            acc = get_active_usage()
            if acc is not None:
                acc.add_json_attempt(is_retry=attempt > 0)
            with node_span("llm.structured_output", "CHAIN"):
                try:
                    parsed = parse_model_json(raw, schema)
                    if hasattr(parsed, "model_dump"):
                        return parsed.model_dump()
                    if not isinstance(parsed, dict):
                        raise ValueError("模型输出非 JSON 对象")
                    return parsed
                except Exception as exc:
                    last_error = exc
                    if attempt == 0:
                        history = [
                            *history,
                            {"role": "assistant", "content": str(raw or "")[:1000]},
                            {
                                "role": "user",
                                "content": f"上一次输出未通过 JSON/Schema 校验（{type(exc).__name__}: {str(exc)[:200]}），请修正并仅输出合法 JSON。",
                            },
                        ]
        raise ModelUnavailable(f"模型返回非法 JSON：{type(last_error).__name__}") from last_error


def build_rag_ports() -> RagPorts:
    """按运行配置构造 RAG 端口集合。"""
    cfg = taozhi_config.load_config()
    return RagPorts(
        hyde=HydeSettings(
            enabled=bool(cfg.hyde_enabled),
            max_tokens=int(
                getattr(
                    cfg, "hyde_max_tokens", getattr(taozhi_config.Config, "hyde_max_tokens", 220)
                )
            ),
            passage_chars=int(
                getattr(
                    cfg,
                    "hyde_passage_chars",
                    getattr(taozhi_config.Config, "hyde_passage_chars", 800),
                )
            ),
        ),
        model=LLMModelGateway(),
        embeddings=EmbeddingPassageEncoder(),
        trace=DiagnosticTraceSink(),
        services=get_services_store(),
        tasks=JobTaskExecutionStore(),
        data=RagDataStoreAdapter(),
        execution=RagExecutionStoreAdapter(),
        compressor=DEFAULT_EVIDENCE_COMPRESSOR,
        verifier=DEFAULT_ANSWER_VERIFIER,
        compactor=DEFAULT_CITATION_COMPACTOR,
    )


def configure_default_rag_ports() -> None:
    """组合根启动入口：配置生产 RAG 端口。"""
    configure_rag_ports(build_rag_ports())
