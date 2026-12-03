"""RAG 领域端口值对象：HyDE 参数与端口集合。"""
from __future__ import annotations

from dataclasses import dataclass

from taozhi.domain.ports.common import TraceSink
from taozhi.domain.ports.documents import EmbeddingEncoder
from taozhi.domain.ports.model import ModelGateway, UsageRecorderFactory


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