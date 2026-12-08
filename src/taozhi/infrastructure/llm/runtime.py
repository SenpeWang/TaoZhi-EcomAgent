"""模型运行期适配器：把 ai 客户端/路由接入领域接口。"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

from taozhi.infrastructure.llm.client import LLMClient, ModelTier as AITier
from taozhi.infrastructure.llm.router import route_audit_scope
from taozhi.infrastructure.llm.text_stream import OutputDeliveryError
from taozhi.domain.interfaces.model_runtime import (
    ModelClient,
    ModelOutputDeliveryError,
    ModelRuntime,
    ModelTier,
    configure_model_runtime,
)


class _Client(ModelClient):
    """LLMClient 接口适配器。"""

    def __init__(self, client: Any) -> None:
        self._client = client

    def chat(self, prompt: str, *, tier: ModelTier | str = ModelTier.FAST, system: str = "",
             max_tokens: int | None = None, allow_overseas: bool | None = None,
             on_delta: Any = None, on_reset: Any = None) -> str:
        """调用模型。"""
        try:
            return self._client.chat(prompt, tier=AITier(tier), system=system,
                                     max_tokens=max_tokens, allow_overseas=allow_overseas,
                                     on_delta=on_delta, on_reset=on_reset)
        except OutputDeliveryError as exc:
            raise ModelOutputDeliveryError(str(exc)) from exc

    def chat_json(self, prompt: str, *, schema: Any = None, schema_hint: str = "",
                  tier: ModelTier | str = ModelTier.FAST, system: str = "", retries: int = 3,
                  default: Any = None, expect: str = "object", max_tokens: int | None = None,
                  allow_overseas: bool | None = None) -> Any:
        """调用结构化模型。"""
        return self._client.chat_json(prompt, schema=schema, schema_hint=schema_hint,
                                      tier=AITier(tier), system=system, retries=retries,
                                      default=default, expect=expect, max_tokens=max_tokens,
                                      allow_overseas=allow_overseas)

    def generate(self, plan: Any, *, schema: Any = None, max_tokens: int | None = None) -> Any:
        """按 PromptPlan 调用模型。"""
        return self._client.generate(plan, schema=schema, max_tokens=max_tokens)

    def close(self) -> None:
        """关闭客户端。"""
        self._client.close()

    def __enter__(self) -> "_Client":
        """进入上下文。"""
        return self

    def __exit__(self, *args: Any) -> bool:
        """退出上下文并关闭客户端。"""
        self.close()
        return False


class DefaultModelRuntime(ModelRuntime):
    """基于 ai 包的默认模型运行期。"""

    @contextmanager
    def client(self, *, on_attempt: Any = None, settings: Any = None,
               allow_overseas: bool = True) -> Iterator[ModelClient]:
        """打开模型客户端。"""
        client = LLMClient(settings=settings, allow_overseas=allow_overseas, on_attempt=on_attempt)
        try:
            yield _Client(client)
        finally:
            client.close()

    def route_audit_scope(self, *, preferred_endpoint_id: str | None = None,
                          on_failover: Any = None) -> Any:
        """打开路由审计上下文。"""
        return route_audit_scope(preferred_endpoint_id=preferred_endpoint_id,
                                 on_failover=on_failover)


def configure_default_model_runtime() -> None:
    """配置默认模型运行期。"""
    configure_model_runtime(DefaultModelRuntime())