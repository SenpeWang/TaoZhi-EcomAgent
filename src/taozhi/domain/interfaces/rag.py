"""RAG 领域端口值对象：HyDE 参数与端口集合。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from taozhi.domain.interfaces.common import TraceSink
from taozhi.domain.interfaces.documents import EmbeddingEncoder
from taozhi.domain.interfaces.model import ModelGateway


@runtime_checkable
class RagDataStore(Protocol):
    """RAG 检索所需的数据访问端口。"""

    def connection(self) -> Any:
        """返回数据库事务上下文。"""

    def conversation_question_reference(
        self,
        conn: Any,
        tenant_id: str,
        owner_id: str,
        conversation_id: str,
        before: Any,
        reference_id: str | None = None,
    ) -> Any:
        """返回会话中此前的问题引用。"""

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
        """执行混合检索并返回候选证据。"""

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
        """对多子查询执行并发混合检索并融合排序。"""

    def sources_valid(self, conn: Any, principal: Any, sources: list[dict], external: bool) -> bool:
        """校验证据来源仍对当前主体可见。"""


@runtime_checkable
class RagExecutionStore(Protocol):
    """RAG 任务执行端口：连接、任务终态、缓存、检查点与权限。"""

    def connection(self) -> Any:
        """返回数据库事务上下文。"""

    def lock_running_job(self, conn: Any, job_id: str, run_version: int) -> dict[str, Any]:
        """锁定并返回运行中任务。"""

    def complete_job(self, conn: Any, **kwargs: Any) -> None:
        """写入任务终态。"""

    def delete_checkpoint_threads(self, conn: Any, patterns: list[str]) -> None:
        """删除任务检查点线程。"""

    def load_principal(self, conn: Any, user_id: str) -> Any:
        """加载主体权限。"""

    def tenant_epoch(self, conn: Any, tenant_id: str) -> int:
        """返回租户权限代际。"""

    def sources_valid(self, conn: Any, principal: Any, sources: list[dict]) -> bool:
        """校验来源可见性。"""

    def semantic_cache(self) -> Any:
        """返回语义缓存实例。"""

    def checkpointer(self) -> Any:
        """返回检查点上下文。"""


@runtime_checkable
class TaskExecutionStore(Protocol):
    """RAG 任务执行所需的连接、锁与模型调用记录。"""

    def connection(self) -> Any:
        """返回事务上下文管理器。"""

    def count_model_calls(self, conn: Any, job_id: str) -> int:
        """返回任务已发生的模型调用次数。"""

    def lock_running_job(self, conn: Any, job_id: str, run_version: int) -> dict[str, Any]:
        """锁定并返回运行中的任务。"""

    def insert_model_call(self, conn: Any, tenant_id: str, job_id: str, role: str) -> str | None:
        """插入模型调用占位记录。"""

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


@dataclass(frozen=True)
class PackedEvidence:
    """证据压缩与预算打包后的输出值对象。"""

    text: str
    count: int
    tokens: int


@runtime_checkable
class EvidenceCompressor(Protocol):
    """上下文压缩与证据打包策略端口。"""

    def pack(
        self,
        evidence: list[dict[str, Any]],
        *,
        quote_cap: int,
        budget_tokens: int,
        profile: Any,
    ) -> PackedEvidence:
        """在 Token 预算内挑选并格式化编号证据。"""


@runtime_checkable
class AnswerVerifier(Protocol):
    """生成答案的结构化/确定性核验策略端口。"""

    def verify(
        self,
        question: str,
        answer: str,
        evidence: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """校验答案引文、数值、算式与冲突并返回核验报告。"""


@runtime_checkable
class CitationCompactor(Protocol):
    """引用槽位压缩与标号重排策略端口。"""

    def compact(
        self,
        answer: str,
        evidence: list[dict[str, Any]],
        cited_indices: list[int],
        *,
        top_slots: int = 5,
    ) -> tuple[str, list[dict[str, Any]], list[int], bool]:
        """将高编号稀疏引用前置重排并同步重映射正文标号。"""


@runtime_checkable
class RerankStrategy(Protocol):
    """检索候选精排策略端口。"""

    def score(self, query: str, passages: list[str]) -> list[float]:
        """对候选片段列表计算与查询的相关性精排分。"""


@dataclass(frozen=True)
class HydeSettings:
    """HyDE 生成参数。"""

    enabled: bool
    max_tokens: int
    passage_chars: int


@dataclass(frozen=True)
class RagPorts:
    """RAG 应用服务运行期依赖与可插拔策略集合。"""

    hyde: HydeSettings
    model: ModelGateway
    embeddings: EmbeddingEncoder
    trace: TraceSink
    tasks: TaskExecutionStore
    data: RagDataStore
    execution: RagExecutionStore
    services: Any = None
    compressor: EvidenceCompressor | None = None
    verifier: AnswerVerifier | None = None
    compactor: CitationCompactor | None = None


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
