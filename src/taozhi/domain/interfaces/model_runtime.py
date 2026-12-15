"""模型运行期接口：应用层通过它调用模型与原生工具调用会话。"""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol, runtime_checkable

from taozhi.domain.ai.provider import AgentModelSession


@dataclass(frozen=True)
class ModelEndpoint:
    """对上层暴露的最小模型通道端点信息，隐藏具体 SDK 与凭据装配细节。"""

    provider_id: str
    base_url: str
    api_key: str
    model_id: str
    timeout: float = 60.0


class ModelTier(str, Enum):
    """模型调用层级。"""

    FAST = "fast"
    STRONG = "strong"
    VISION = "vision"

    def __str__(self) -> str:
        """返回原始字符串枚举值。"""
        return str(self.value)


@runtime_checkable
class ModelClient(Protocol):
    """模型客户端契约。"""

    def chat(
        self,
        prompt: str,
        *,
        tier: ModelTier | str = ModelTier.FAST,
        system: str = "",
        max_tokens: int | None = None,
        allow_overseas: bool | None = None,
        on_delta: Any = None,
        on_reset: Any = None,
    ) -> str:
        """调用模型。"""
        ...

    def chat_json(
        self,
        prompt: str,
        *,
        schema: Any = None,
        schema_hint: str = "",
        tier: ModelTier | str = ModelTier.FAST,
        system: str = "",
        retries: int = 3,
        default: Any = None,
        max_tokens: int | None = None,
        allow_overseas: bool | None = None,
    ) -> Any:
        """调用结构化模型。"""
        ...

    def close(self) -> None:
        """关闭客户端。"""

    def __enter__(self) -> ModelClient:
        """进入上下文。"""

    def __exit__(self, *args: Any) -> bool:
        """退出上下文。"""


@runtime_checkable
class ModelRuntime(Protocol):
    """模型运行期工厂契约：一次性补全客户端与原生工具调用会话。"""

    def client(
        self, *, on_attempt: Any = None, settings: Any = None, allow_overseas: bool = True
    ) -> AbstractContextManager[ModelClient]:
        """打开模型客户端。"""
        ...

    def agent_client(
        self,
        *,
        settings: Any = None,
        allow_overseas: bool = True,
        tier: Any = "fast",
        on_attempt: Any = None,
    ) -> AbstractContextManager[AgentModelSession]:
        """打开原生工具调用模型会话。"""
        ...

    def resolve_endpoint(
        self,
        *,
        tier: ModelTier | str = ModelTier.FAST,
        allow_overseas: bool = True,
        settings: Any = None,
    ) -> ModelEndpoint:
        """按优先级与模型档位解析首个已配置凭据的模型端点。"""
        ...


_runtime: ModelRuntime | None = None


def configure_model_runtime(runtime: ModelRuntime) -> None:
    """由组合根注入模型运行期。"""
    global _runtime
    _runtime = runtime


def get_model_runtime() -> ModelRuntime:
    """返回模型运行期。"""
    if _runtime is None:
        raise RuntimeError("ModelRuntime 未配置；请在组合根注入")
    return _runtime
