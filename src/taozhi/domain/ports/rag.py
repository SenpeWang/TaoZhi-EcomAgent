"""RAG 领域端口值对象：HyDE 参数与端口集合。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from typing import Protocol, runtime_checkable

from taozhi.domain.ports.common import TraceSink
from taozhi.domain.ports.documents import EmbeddingEncoder
from taozhi.domain.ports.model import ModelGateway, UsageRecorderFactory


@runtime_checkable
class TaskExecutionStore(Protocol):
    """RAG 任务执行所需的连接、锁与模型调用记录。"""

    def connection(self) -> Any:
        """返回事务上下文管理器。"""
        ...

    def count_model_calls(self, conn: Any, job_id: str) -> int:
        """返回任务已发生的模型调用次数。"""
        ...

    def lock_running_job(self, conn: Any, job_id: str, run_version: int) -> dict[str, Any]:
        """锁定并返回运行中的任务。"""
        ...

    def insert_model_call(self, conn: Any, tenant_id: str, job_id: str, role: str) -> str | None:
        """插入模型调用占位记录。"""
        ...

    def update_model_call(self, conn: Any, call_id: str, elapsed_ms: int, prompt_tokens: int,
                          completion_tokens: int, outcome: str) -> None:
        """更新模型调用结果。"""
        ...


@dataclass(frozen=True)
class HydeSettings:
    """HyDE 生成参数。"""

    enabled: bool
    max_tokens: int
    passage_chars: int


@dataclass(frozen=True)
class RagPorts:
    """RAG 应用服务运行期依赖。"""

    hyde: HydeSettings
    model: ModelGateway
    embeddings: EmbeddingEncoder
    usage: UsageRecorderFactory
    trace: TraceSink
    tasks: TaskExecutionStore


_ports: RagPorts | None = None


def configure_rag_ports(ports: RagPorts) -> None:
    """由组合根在进程启动时注入 RAG 端口。"""
    global _ports
    _ports = ports


def get_rag_ports() -> RagPorts:
    """返回已配置的 RAG 端口。"""
    if _ports is None:
        raise RuntimeError("RAG ports 未配置；请在组合根调用 configure_rag_ports")
    return _ports