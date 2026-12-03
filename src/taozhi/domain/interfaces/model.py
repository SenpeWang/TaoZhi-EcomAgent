"""模型与用量端口：应用服务不直接创建 LLM 客户端或访问模型调用表。"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


class ModelError(Exception):
    """模型端口错误基类。"""


class ModelUnavailable(ModelError):
    """模型通道不可用。"""


class ModelTimeout(ModelError):
    """模型调用超时。"""


@runtime_checkable
class ModelGateway(Protocol):
    """文本生成与结构化生成。"""

    def chat(self, messages: list[dict[str, str]], *, tier: str = "fast",
             system: str = "", max_tokens: int | None = None) -> str:
        """调用模型并返回正文。"""
        ...

    def chat_json(self, messages: list[dict[str, str]], *, schema: Any,
                  tier: str = "fast", system: str = "") -> dict[str, Any]:
        """调用模型并返回结构化 JSON。"""
        ...


@runtime_checkable
class UsageRecorder(Protocol):
    """模型调用预算与用量记录。"""

    def remaining(self, job_id: str) -> int:
        """返回任务剩余可调用次数。"""
        ...

    def record(self, tenant_id: str, job_id: str, role: str, elapsed_ms: int,
               prompt_tokens: int, completion_tokens: int, outcome: str) -> None:
        """记录一次调用事实。"""
        ...


@runtime_checkable
class UsageRecorderFactory(Protocol):
    """按任务上下文创建用量记录器。"""

    def for_job(self, conn: Any, principal: Any, job: dict[str, Any]) -> UsageRecorder:
        """返回绑定到任务与事务连接的记录器。"""
        ...