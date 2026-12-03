"""会话记忆适配器：把现有 memory 服务接到领域接口。"""
from __future__ import annotations

from typing import Any

from taozhi.domain.interfaces.memory import ConversationMemory, MemoryStore, configure_conversation_memory
from taozhi.infrastructure.memory.service import get_followup_context, get_memory_store


class _StoreAdapter(MemoryStore):
    """MemoryStore 适配器。"""

    def __init__(self, store: Any) -> None:
        self._store = store

    def remember_fact(self, *, subject: str, predicate: str, object_val: str,
                      confidence: float = 0.8, source: str = "") -> None:
        """写入事实。"""
        self._store.remember_fact(subject=subject, predicate=predicate, object_val=object_val,
                                  confidence=confidence, source=source)


class MemoryAdapter(ConversationMemory):
    """ConversationMemory 适配器。"""

    def get_followup_context(self, conn: Any, principal: Any, question: str,
                             input_level: int, conversation_id: str, *, before: Any) -> Any:
        """返回追问上下文。"""
        return get_followup_context(conn, principal, question, input_level, conversation_id, before=before)

    def store(self, *, tenant_id: str) -> MemoryStore:
        """返回记忆库。"""
        return _StoreAdapter(get_memory_store(tenant_id=tenant_id))


def configure_default_conversation_memory() -> None:
    """配置默认会话记忆适配器。"""
    configure_conversation_memory(MemoryAdapter())