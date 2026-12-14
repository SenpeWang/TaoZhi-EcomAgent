"""会话记忆领域接口：应用层通过端口访问记忆实现，不直接依赖基础设施。"""

from __future__ import annotations

from collections.abc import Sequence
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


_memory: ConversationMemory | None = None


def configure_conversation_memory(memory: ConversationMemory) -> None:
    """由组合根注入会话记忆适配器。"""
    global _memory
    _memory = memory


def get_conversation_memory() -> ConversationMemory:
    """返回会话记忆适配器。"""
    if _memory is None:
        raise RuntimeError("ConversationMemory 未配置；请在组合根注入")
    return _memory
