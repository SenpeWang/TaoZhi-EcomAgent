"""模型运行期接口：应用层通过它调用模型、路由审计与流式异常。"""
from __future__ import annotations

from contextlib import AbstractContextManager
from enum import Enum
from typing import Any, Protocol, runtime_checkable


class ModelTier(str, Enum):
    """模型调用层级。"""

    FAST = "fast"
    STRONG = "strong"
    VISION = "vision"


class ModelOutputDeliveryError(RuntimeError):
    """正文流式事件交付失败。"""


@runtime_checkable
class ModelClient(Protocol):
    """模型客户端契约。"""

    def chat(self, prompt: str, *, tier: ModelTier | str = ModelTier.FAST, system: str = "",
             max_tokens: int | None = None, allow_overseas: bool | None = None,
             on_delta: Any = None, on_reset: Any = None) -> str:
        """调用模型。"""
        ...

    def chat_json(self, prompt: str, *, schema: Any = None, schema_hint: str = "",
                  tier: ModelTier | str = ModelTier.FAST, system: str = "", retries: int = 3,
                  default: Any = None, expect: str = "object", max_tokens: int | None = None,
                  allow_overseas: bool | None = None) -> Any:
        """调用结构化模型。"""
        ...

    def close(self) -> None:
        """关闭客户端。"""
        ...

    def __enter__(self) -> "ModelClient":
        """进入上下文。"""
        ...

    def __exit__(self, *args: Any) -> bool:
        """退出上下文。"""
        ...


@runtime_checkable
class ModelRuntime(Protocol):
    """模型运行期工厂与路由审计契约。"""

    def client(self, *, on_attempt: Any = None, settings: Any = None,
               allow_overseas: bool = True) -> AbstractContextManager[ModelClient]:
        """打开模型客户端。"""
        ...

    def route_audit_scope(self, *, preferred_endpoint_id: str | None = None,
                          on_failover: Any = None) -> AbstractContextManager[Any]:
        """打开路由审计上下文。"""
        ...

    def is_output_delivery_error(self, exc: BaseException) -> bool:
        """判断是否为流式正文交付失败。"""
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