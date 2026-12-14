"""会话记忆适配器：把现有 memory 服务接到领域接口。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from taozhi.domain.interfaces.memory import (
    ConversationMemory,
    MemoryStore,
    configure_conversation_memory,
)
from taozhi.infrastructure.memory.service import get_followup_context, get_memory_store
from taozhi.infrastructure.persistence import conversation_digest_repo


class _StoreAdapter(MemoryStore):
    """MemoryStore 适配器。"""

    def __init__(self, store: Any) -> None:
        self._store = store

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
        """写入一条事实。"""
        self._store.remember_fact(
            subject=subject,
            predicate=predicate,
            object_val=object_val,
            confidence=confidence,
            source=source,
            source_refs=source_refs,
        )

    def recall_facts(
        self, *, query: str, limit: int, min_confidence: float, half_life_days: float
    ) -> list[dict]:
        """按相关度召回事实。"""
        return self._store.recall_facts(
            query=query, limit=limit, min_confidence=min_confidence, half_life_days=half_life_days
        )

    def remember_rule(self, *, text: str, category: str, source: str, confidence: float) -> None:
        """写入一条长效规则。"""
        self._store.remember_rule(
            text=text, category=category, source=source, confidence=confidence
        )

    def recall_rules(self, *, category: str | None, limit: int) -> list[dict]:
        """按类别召回规则。"""
        return self._store.recall_rules(category=category, limit=limit)


class MemoryAdapter(ConversationMemory):
    """ConversationMemory 适配器。"""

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
        """返回追问上下文。"""
        return get_followup_context(
            conn, principal, question, input_level, conversation_id, before=before
        )

    def store(self, *, tenant_id: str) -> MemoryStore:
        """返回租户记忆库。"""
        return _StoreAdapter(get_memory_store(tenant_id=tenant_id))

    def load_digest(self, conn: Any, principal: Any, conversation_id: str) -> dict | None:
        """读取会话摘要。"""
        return conversation_digest_repo.load(
            conn,
            tenant_id=principal.tenant_id,
            owner_id=principal.id,
            conversation_id=conversation_id,
        )

    def save_digest(
        self,
        conn: Any,
        principal: Any,
        conversation_id: str,
        digest: dict,
        covered_job_ids: Sequence[str],
    ) -> None:
        """写入会话摘要与已覆盖任务编号。"""
        conversation_digest_repo.upsert(
            conn,
            tenant_id=principal.tenant_id,
            owner_id=principal.id,
            conversation_id=conversation_id,
            digest=digest,
            covered_job_ids=covered_job_ids,
        )


def configure_default_conversation_memory() -> None:
    """配置默认会话记忆适配器。"""
    configure_conversation_memory(MemoryAdapter())
