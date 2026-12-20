"""会话记忆领域接口：应用层通过端口访问记忆实现，不直接依赖基础设施。"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class MemoryStore(Protocol):
    """租户隔离的长效事实与规则存储。"""

    def remember_fact(
        self,
        *,
        subject: str,
        predicate: str,
        object_val: str,
        confidence: float = 0.8,
        source: str = "",
        source_refs: Sequence[str] = (),
    ) -> None:
        """写入一条已核验事实。"""

    def recall_facts(
        self, *, query: str, limit: int, min_confidence: float, half_life_days: float
    ) -> list[dict]:
        """按相关度、置信度与时效召回事实。"""

    def remember_rule(self, *, text: str, category: str, source: str, confidence: float) -> None:
        """写入一条长效规则。"""

    def recall_rules(self, *, category: str | None, limit: int) -> list[dict]:
        """按类别召回长效规则。"""


@runtime_checkable
class ConversationMemory(Protocol):
    """会话追问上下文、租户记忆库与会话摘要端口。"""

    def get_followup_context(
        self,
        conn: Any,
        principal: Any,
        question: str,
        input_level: int,
        conversation_id: str,
        *,
        before: Any,
    ) -> Any:
        """返回追问上下文与来源。"""

    def store(self, *, tenant_id: str) -> MemoryStore:
        """返回租户记忆库。"""

    def load_digest(self, conn: Any, principal: Any, conversation_id: str) -> dict | None:
        """读取会话摘要。"""

    def save_digest(
        self,
        conn: Any,
        principal: Any,
        conversation_id: str,
        digest: dict,
        covered_job_ids: Sequence[str],
    ) -> None:
        """写入会话摘要与已覆盖任务编号。"""


@runtime_checkable
class MemorySystem(Protocol):
    """记忆大类统一对外门面：收口长期记忆、会话摘要、工作记忆与上下文压缩。"""

    def recall_long_term(
        self,
        *,
        tenant_id: str,
        query: str,
        limit: int,
        min_confidence: float,
        half_life_days: float,
    ) -> list[dict]:
        """按租户召回排序后的长期事实；异常时安全降级返回空列表。"""

    def remember_fact(
        self,
        *,
        tenant_id: str,
        subject: str,
        predicate: str,
        object_val: str,
        confidence: float = 0.8,
        source: str = "",
        source_refs: Sequence[str] = (),
    ) -> None:
        """向租户长期记忆写入一条已核验事实。"""

    def render_long_term(self, facts: Sequence[Mapping[str, Any]], *, max_chars: int) -> str:
        """把长期事实渲染为受字符预算约束的提示块。"""

    def get_followup_context(
        self,
        conn: Any,
        principal: Any,
        question: str,
        input_level: int,
        conversation_id: str,
        *,
        before: Any,
    ) -> Any:
        """召回多轮追问所需的历史授权上下文与来源。"""

    def load_digest(self, conn: Any, principal: Any, conversation_id: str) -> dict | None:
        """读取多轮会话摘要。"""

    def save_digest(
        self,
        conn: Any,
        principal: Any,
        conversation_id: str,
        digest: dict,
        covered_job_ids: Sequence[str],
    ) -> None:
        """写入多轮会话摘要与已覆盖任务编号。"""

    def render_digest(self, digest: Mapping[str, Any] | None, *, max_chars: int) -> str:
        """把会话摘要渲染为非证据背景提示块。"""

    def digest_claims(
        self,
        findings: Sequence[Mapping[str, Any]],
        evidence: Sequence[Mapping[str, Any]],
    ) -> list[dict]:
        """把本轮已核验结论整理为带文档来源的摘要条目。"""

    def load_working_memory(self, raw: Mapping[str, Any] | None) -> Any:
        """从检查点字典恢复单次任务的工作记忆对象。"""

    def normalize_working_steps(
        self,
        raw_steps: Sequence[Mapping[str, Any]],
        previous: Sequence[Mapping[str, Any]],
        *,
        max_steps: int,
        title_chars: int,
        notes_chars: int,
    ) -> tuple[list[dict], int]:
        """校验并归一化模型输出的工作步骤。"""

    def token_profile(self, settings: Any) -> Any:
        """按运行配置构造 Token 估算参数。"""

    def context_budget(self, settings: Any) -> Any:
        """按运行配置构造上下文窗口预算。"""

    def measure_window(self, sections: Mapping[str, str], *, profile: Any) -> dict[str, int]:
        """计量各上下文分段的 Token 占用。"""

    def compact_evidence(
        self,
        evidence: Sequence[Mapping[str, Any]],
        *,
        budget_tokens: int,
        keep_recent: int,
        excerpt_chars: int,
        profile: Any,
        summarizer: Callable[[str], str] | None = None,
    ) -> Any:
        """按预算执行证据压缩与可选摘要。"""


_memory: ConversationMemory | None = None
_memory_system: MemorySystem | None = None


def configure_conversation_memory(memory: ConversationMemory) -> None:
    """由组合根注入会话记忆适配器。"""
    global _memory
    _memory = memory


def get_conversation_memory() -> ConversationMemory:
    """返回会话记忆适配器。"""
    if _memory is None:
        raise RuntimeError("ConversationMemory 未配置；请在组合根注入")
    return _memory


def configure_memory_system(system: MemorySystem) -> None:
    """由组合根注入记忆大类门面实现。"""
    global _memory_system
    _memory_system = system


def get_memory_system() -> MemorySystem:
    """返回已装配的记忆大类门面实现。"""
    if _memory_system is None:
        raise RuntimeError("MemorySystem 未配置；请在组合根注入")
    return _memory_system
