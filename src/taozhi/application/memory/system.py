"""记忆大类默认门面实现：统一编排长期记忆、会话摘要、工作记忆与上下文压缩。"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from taozhi.application.memory.compression import compact_evidence as _compact_evidence
from taozhi.application.memory.context import (
    ContextWindow,
    context_budget as _context_budget,
    token_profile as _token_profile,
)
from taozhi.application.memory.recall import (
    digest_claims as _digest_claims,
    recall_long_term as _recall_long_term,
    render_digest as _render_digest,
    render_long_term as _render_long_term,
)
from taozhi.application.memory.working import (
    WorkingMemory,
    normalize_working_steps as _normalize_working_steps,
)
from taozhi.domain.interfaces.memory import (
    ConversationMemory,
    configure_memory_system,
    get_conversation_memory,
)


class DefaultMemorySystem:
    """默认记忆大类门面：组合存储适配器与分层记忆策略，对外暴露单一稳定接口。"""

    def __init__(self, backend: ConversationMemory | None = None) -> None:
        """初始化默认记忆门面。

        Args:
            backend: 可选会话/长期存储适配器；省略时延迟读取组合根已装配的 ConversationMemory。
        """
        self._backend = backend

    def _memory(self) -> ConversationMemory:
        """返回底层会话与长期记忆存储适配器。"""
        return self._backend if self._backend is not None else get_conversation_memory()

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
        return _recall_long_term(
            store=self._memory().store(tenant_id=tenant_id),
            query=query,
            limit=limit,
            min_confidence=min_confidence,
            half_life_days=half_life_days,
        )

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
        self._memory().store(tenant_id=tenant_id).remember_fact(
            subject=subject,
            predicate=predicate,
            object_val=object_val,
            confidence=confidence,
            source=source,
            source_refs=source_refs,
        )

    def render_long_term(self, facts: Sequence[Mapping[str, Any]], *, max_chars: int) -> str:
        """把长期事实渲染为受字符预算约束的提示块。"""
        return _render_long_term(facts, max_chars=max_chars)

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
        return self._memory().get_followup_context(
            conn,
            principal,
            question,
            input_level,
            conversation_id,
            before=before,
        )

    def load_digest(self, conn: Any, principal: Any, conversation_id: str) -> dict | None:
        """读取多轮会话摘要。"""
        return self._memory().load_digest(conn, principal, conversation_id)

    def save_digest(
        self,
        conn: Any,
        principal: Any,
        conversation_id: str,
        digest: dict,
        covered_job_ids: Sequence[str],
    ) -> None:
        """写入多轮会话摘要与已覆盖任务编号。"""
        self._memory().save_digest(conn, principal, conversation_id, digest, covered_job_ids)

    def render_digest(self, digest: Mapping[str, Any] | None, *, max_chars: int) -> str:
        """把会话摘要渲染为非证据背景提示块。"""
        return _render_digest(digest, max_chars=max_chars)

    def digest_claims(
        self,
        findings: Sequence[Mapping[str, Any]],
        evidence: Sequence[Mapping[str, Any]],
    ) -> list[dict]:
        """把本轮已核验结论整理为带文档来源的摘要条目。"""
        return _digest_claims(findings, evidence)

    def load_working_memory(self, raw: Mapping[str, Any] | None) -> WorkingMemory:
        """从检查点字典恢复单次任务的工作记忆对象。"""
        return WorkingMemory.from_dict(raw)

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
        return _normalize_working_steps(
            raw_steps,
            previous,
            max_steps=max_steps,
            title_chars=title_chars,
            notes_chars=notes_chars,
        )

    def token_profile(self, settings: Any) -> Any:
        """按运行配置构造 Token 估算参数。"""
        return _token_profile(settings)

    def context_budget(self, settings: Any) -> Any:
        """按运行配置构造上下文窗口预算。"""
        return _context_budget(settings)

    def measure_window(self, sections: Mapping[str, str], *, profile: Any) -> dict[str, int]:
        """计量各上下文分段的 Token 占用。"""
        return ContextWindow(sections=dict(sections)).tokens(profile=profile)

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
        return _compact_evidence(
            evidence,
            budget_tokens=budget_tokens,
            keep_recent=keep_recent,
            excerpt_chars=excerpt_chars,
            profile=profile,
            summarizer=summarizer,
        )


def configure_default_memory_system() -> None:
    """组合根入口：装配默认记忆大类门面。"""
    configure_memory_system(DefaultMemorySystem())
