"""企业知识问答受控检索、多专家核验与答复发布状态机。"""
from __future__ import annotations

from taozhi.application.common.task_guard import traced_node
from .intent import route_question
from .phases import (
    TRANSITIONS,
    RagNode,
    route_after_question,
    route_after_retrieve,
)
from .publication import finalize_answer
from .retrieval import fetch_live_data, retrieve
from .specialists import run_specialists
from .state import State


def build_rag_workflow(checkpointer):
    """编译“路由 → 取数或检索 → 专家核验 → 定稿”的有向无环图。"""
    from langgraph.graph import END, START, StateGraph

    builder = StateGraph(State)
    for node, func in (
        (RagNode.ROUTE_QUESTION, route_question),
        (RagNode.FETCH_LIVE_DATA, fetch_live_data),
        (RagNode.RETRIEVE, retrieve),
        (RagNode.SPECIALISTS, run_specialists),
        (RagNode.FINALIZE_ANSWER, finalize_answer),
    ):
        builder.add_node(node.value, traced_node(node.value, func))

    builder.add_edge(START, RagNode.ROUTE_QUESTION.value)
    builder.add_conditional_edges(
        RagNode.ROUTE_QUESTION.value,
        route_after_question,
        [node.value for node in TRANSITIONS[RagNode.ROUTE_QUESTION]],
    )
    builder.add_edge(RagNode.FETCH_LIVE_DATA.value, RagNode.FINALIZE_ANSWER.value)
    builder.add_conditional_edges(
        RagNode.RETRIEVE.value,
        route_after_retrieve,
        [node.value for node in TRANSITIONS[RagNode.RETRIEVE]],
    )
    builder.add_edge(RagNode.SPECIALISTS.value, RagNode.FINALIZE_ANSWER.value)
    builder.add_edge(RagNode.FINALIZE_ANSWER.value, END)
    return builder.compile(checkpointer=checkpointer)
