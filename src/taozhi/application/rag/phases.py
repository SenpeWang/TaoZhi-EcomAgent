"""企业知识问答工作流的节点、阶段与合法转移契约（v4 四节点受控架构）。

状态轮转：

    query_planned ──retrieve_evidence──▶ evidence_ready ──generate_answer──▶ answer_generated ──verify_and_finalize──▶ answer_finalized
    evidence_ready ──verify_and_finalize──▶ answer_finalized
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from typing import Any


class RagNode(str, Enum):
    """知识问答工作流的节点标识。"""

    PLAN_QUERY = "plan_query"
    RETRIEVE_EVIDENCE = "retrieve_evidence"
    GENERATE_ANSWER = "generate_answer"
    VERIFY_AND_FINALIZE = "verify_and_finalize"


class RagPhase(str, Enum):
    """节点完成后写入 ``State.phase`` 的阶段值。"""

    QUERY_PLANNED = "query_planned"
    EVIDENCE_READY = "evidence_ready"
    ANSWER_GENERATED = "answer_generated"
    ANSWER_FINALIZED = "answer_finalized"


NODE_PHASE: dict[RagNode, RagPhase] = {
    RagNode.PLAN_QUERY: RagPhase.QUERY_PLANNED,
    RagNode.RETRIEVE_EVIDENCE: RagPhase.EVIDENCE_READY,
    RagNode.GENERATE_ANSWER: RagPhase.ANSWER_GENERATED,
    RagNode.VERIFY_AND_FINALIZE: RagPhase.ANSWER_FINALIZED,
}

TRANSITIONS: dict[RagNode, frozenset[RagNode]] = {
    RagNode.PLAN_QUERY: frozenset({RagNode.RETRIEVE_EVIDENCE}),
    RagNode.RETRIEVE_EVIDENCE: frozenset({RagNode.GENERATE_ANSWER, RagNode.VERIFY_AND_FINALIZE}),
    RagNode.GENERATE_ANSWER: frozenset({RagNode.VERIFY_AND_FINALIZE}),
    RagNode.VERIFY_AND_FINALIZE: frozenset(),
}

RAG_GRAPH_VERSION = "v4"


def _route(current: RagNode, target: RagNode) -> str:
    """校验目标节点属于当前节点的合法转移，并返回 LangGraph 节点 ID。"""
    if target not in TRANSITIONS[current]:
        raise ValueError(f"非法状态转移：{current.value} → {target.value}")
    return target.value


def route_after_retrieve(state: Mapping[str, Any]) -> str:
    """检索与权限门禁后：外发允许且有授权证据时进入流式生成，否则直接定稿降级。"""
    target = (
        RagNode.GENERATE_ANSWER
        if state.get("retrieval_decision") == "generate_answer"
        else RagNode.VERIFY_AND_FINALIZE
    )
    return _route(RagNode.RETRIEVE_EVIDENCE, target)
