"""企业知识问答 RAG v4 工作流状态结构。"""

from __future__ import annotations

from typing import Any, TypedDict

from taozhi.domain.knowledge_answer import AnswerBasis, PublicSource, VerificationIssue
from taozhi.domain.rag_verification import RetrievalDecision

from .phases import RagPhase


class State(TypedDict, total=False):
    """企业知识问答 LangGraph 状态契约。

    ``phase`` 记录当前已完成节点写入的阶段：
    ``query_planned`` 写 ``query_plan`` 与 ``conversation_id``；
    ``evidence_ready`` 写 ``evidence``、``sources`` 与 ``retrieval_decision``；
    ``answer_generated`` 写 ``draft_answer``、``draft_streamed`` 与 ``verification_issue``；
    ``answer_finalized`` 写 ``answer``、``answer_basis``、``used_indices``、``review`` 与 ``hard_block``。
    """

    job_id: str
    run_version: int
    conversation_id: str
    phase: RagPhase
    question: str
    entry_plan: dict[str, Any]
    query_plan: dict[str, Any]
    has_recalled_context: bool
    conversation_digest: dict[str, Any]
    evidence: list[dict[str, Any]]
    prior_question_id: str | None
    retrieval_decision: RetrievalDecision
    retrieval_search_count: int
    retrieval_retry_reason: str
    draft_answer: str
    draft_streamed: bool
    verification_issue: VerificationIssue
    used_indices: list[int]
    excerpt_indices: list[int]
    missing: list[str]
    model_calls: int
    hard_block: bool
    answer: str
    answer_basis: AnswerBasis
    guidance: str
    public_sources: list[PublicSource]
    sources: list[dict[str, Any]]
    external_blocked: bool
    review: bool
    input_level: int
    usage: list[dict[str, Any]]
    timing: dict[str, Any]
    degraded: dict[str, Any]
    token_usage: dict[str, Any]
