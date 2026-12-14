"""企业知识问答四节点受控检索、单次流式生成与防幻觉定稿状态机（v4）。"""

from __future__ import annotations

from taozhi.application.common.task_guard import traced_node

from .generator import generate_answer
from .phases import TRANSITIONS, RagNode, route_after_retrieve
from .planner import plan_query
from .publication import verify_and_finalize
from .retrieval import retrieve_evidence
from .state import State


def build_rag_workflow(checkpointer):
    """编译“查询规划 → 多路检索与补查 → 受控流式生成 → 核验定稿”的 DAG 状态机。"""
    from langgraph.graph import END, START, StateGraph

    builder = StateGraph(State)
    for node, func in (
        (RagNode.PLAN_QUERY, plan_query),
        (RagNode.RETRIEVE_EVIDENCE, retrieve_evidence),
        (RagNode.GENERATE_ANSWER, generate_answer),
        (RagNode.VERIFY_AND_FINALIZE, verify_and_finalize),
    ):
        builder.add_node(node.value, traced_node(node.value, func))

    builder.add_edge(START, RagNode.PLAN_QUERY.value)
    builder.add_edge(RagNode.PLAN_QUERY.value, RagNode.RETRIEVE_EVIDENCE.value)
    builder.add_conditional_edges(
        RagNode.RETRIEVE_EVIDENCE.value,
        route_after_retrieve,
        [node.value for node in TRANSITIONS[RagNode.RETRIEVE_EVIDENCE]],
    )
    builder.add_edge(RagNode.GENERATE_ANSWER.value, RagNode.VERIFY_AND_FINALIZE.value)
    builder.add_edge(RagNode.VERIFY_AND_FINALIZE.value, END)
    return builder.compile(checkpointer=checkpointer)
