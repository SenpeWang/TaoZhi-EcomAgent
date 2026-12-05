"""知识问答工作流的节点、阶段与合法转移契约。

命名约定：
- 节点是动作，使用“动词 + 宾语”；
- 阶段是动作完成后的状态，使用过去分词；
- 合法转移只在本模块定义，图装配、路由、轨迹与测试共用同一份口径。

状态轮转：

    question_routed ──fetch_live_data──▶ live_data_loaded ──finalize_answer──▶ answer_finalized
    question_routed ──retrieve──▶ context_ready ──specialists──▶ claims_extracted ──finalize_answer──▶ answer_finalized
    context_ready ──finalize_answer──▶ answer_finalized
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Mapping


class RagNode(str, Enum):
    """知识问答工作流的节点标识。"""

    ROUTE_QUESTION = "route_question"
    FETCH_LIVE_DATA = "fetch_live_data"
    RETRIEVE = "retrieve"
    SPECIALISTS = "specialists"
    FINALIZE_ANSWER = "finalize_answer"


class RagPhase(str, Enum):
    """节点完成后写入 ``State.phase`` 的阶段值。"""

    QUESTION_ROUTED = "question_routed"
    LIVE_DATA_LOADED = "live_data_loaded"
    CONTEXT_READY = "context_ready"
    CLAIMS_EXTRACTED = "claims_extracted"
    ANSWER_FINALIZED = "answer_finalized"


NODE_PHASE: dict[RagNode, RagPhase] = {
    RagNode.ROUTE_QUESTION: RagPhase.QUESTION_ROUTED,
    RagNode.FETCH_LIVE_DATA: RagPhase.LIVE_DATA_LOADED,
    RagNode.RETRIEVE: RagPhase.CONTEXT_READY,
    RagNode.SPECIALISTS: RagPhase.CLAIMS_EXTRACTED,
    RagNode.FINALIZE_ANSWER: RagPhase.ANSWER_FINALIZED,
}

TRANSITIONS: dict[RagNode, frozenset[RagNode]] = {
    RagNode.ROUTE_QUESTION: frozenset({RagNode.FETCH_LIVE_DATA, RagNode.RETRIEVE}),
    RagNode.FETCH_LIVE_DATA: frozenset({RagNode.FINALIZE_ANSWER}),
    RagNode.RETRIEVE: frozenset({RagNode.SPECIALISTS, RagNode.FINALIZE_ANSWER}),
    RagNode.SPECIALISTS: frozenset({RagNode.FINALIZE_ANSWER}),
    RagNode.FINALIZE_ANSWER: frozenset(),
}

RAG_GRAPH_VERSION = "v3"

_RETRY_DECISIONS = frozenset({"retry_weak_evidence", "retry_low_confidence"})


def _route(current: RagNode, target: RagNode) -> str:
    """校验目标节点属于当前节点的合法转移，并返回 LangGraph 节点 ID。"""
    if target not in TRANSITIONS[current]:
        raise ValueError(f"非法状态转移：{current.value} → {target.value}")
    return target.value


def route_after_question(state: Mapping[str, Any]) -> str:
    """问题路由后：存在实时业务字段时读取业务数据，否则检索授权资料。"""
    target = RagNode.FETCH_LIVE_DATA if state.get("live_fields") else RagNode.RETRIEVE
    return _route(RagNode.ROUTE_QUESTION, target)


def route_after_retrieve(state: Mapping[str, Any]) -> str:
    """检索与权限门禁后：可核验时进入专家，否则直接定稿。"""
    target = (
        RagNode.SPECIALISTS
        if state.get("retrieval_decision") == "run_specialists"
        else RagNode.FINALIZE_ANSWER
    )
    return _route(RagNode.RETRIEVE, target)
