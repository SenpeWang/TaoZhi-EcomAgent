"""会话记忆领域接口：应用层不直接依赖 core.memory 实现。"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class MemoryStore(Protocol):
    """租户隔离的长效事实存储。"""

    def remember_fact(self, *, subject: str, predicate: str, object_val: str,
                      confidence: float = 0.8, source: str = "") -> None:
        """写入一条已核验事实。"""
        ...


@runtime_checkable
class ConversationMemory(Protocol):
    """会话追问上下文与记忆存储端口。"""

    def get_followup_context(self, conn: Any, principal: Any, question: str,
                             input_level: int, conversation_id: str, *, before: Any) -> Any:
        """返回追问上下文与来源。"""
        ...

    def store(self, *, tenant_id: str) -> MemoryStore:
        """返回租户记忆库。"""
        ...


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