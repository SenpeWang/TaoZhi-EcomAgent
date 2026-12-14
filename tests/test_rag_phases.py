"""知识问答 v4 四节点工作流的阶段、转移与状态机契约。"""

from types import SimpleNamespace

from langgraph.checkpoint.memory import InMemorySaver

from taozhi.application.rag import planner, publication
from taozhi.application.rag.phases import (
    NODE_PHASE,
    RAG_GRAPH_VERSION,
    TRANSITIONS,
    RagNode,
    RagPhase,
    route_after_retrieve,
)
from taozhi.application.rag.workflow import build_rag_workflow


def test_every_node_has_exactly_one_phase():
    """每个节点对应唯一阶段，且所有阶段都被使用。"""
    assert RAG_GRAPH_VERSION == "v4"
    assert set(NODE_PHASE) == set(RagNode)
    assert set(NODE_PHASE.values()) == set(RagPhase)


def test_transitions_form_a_single_terminal_dag():
    """转移图连通、只有核验定稿节点没有出边。"""
    assert TRANSITIONS[RagNode.VERIFY_AND_FINALIZE] == frozenset()
    assert all(TRANSITIONS[node] for node in RagNode if node is not RagNode.VERIFY_AND_FINALIZE)

    reachable = {RagNode.PLAN_QUERY}
    frontier = [RagNode.PLAN_QUERY]
    while frontier:
        for target in TRANSITIONS[frontier.pop()]:
            if target not in reachable:
                reachable.add(target)
                frontier.append(target)
    assert reachable == set(RagNode)


def test_routes_only_return_declared_targets():
    """条件路由函数在代表性门禁决策下只返回转移表声明的目标。"""
    assert (
        route_after_retrieve({"retrieval_decision": "generate_answer"})
        == RagNode.GENERATE_ANSWER.value
    )
    for decision in (
        "sufficient_evidence",
        "no_authorized_evidence",
        "external_processing_blocked",
        "no_finance_evidence",
    ):
        assert (
            route_after_retrieve({"retrieval_decision": decision})
            == RagNode.VERIFY_AND_FINALIZE.value
        )


def test_compiled_graph_contains_every_contract_node():
    """编译出的 LangGraph 节点集合与 v4 契约一致。"""
    nodes = set(build_rag_workflow(InMemorySaver()).get_graph().nodes)
    assert {node.value for node in RagNode} <= nodes


def test_plan_and_finalize_nodes_return_their_phase(monkeypatch):
    """规划与核验定稿节点均返回对应阶段值。"""
    job = {"question": "资料说明", "input_level": 1, "payload": {}}
    monkeypatch.setattr(planner, "validate_task_execution", lambda *_: (None, job))
    monkeypatch.setattr(
        planner.taozhi_config, "get_settings", lambda: SimpleNamespace(has_llm=False)
    )
    planned = planner.plan_query({})
    assert planned["phase"] == RagPhase.QUERY_PLANNED.value
    assert planned["query_plan"]["sub_queries"] == ["资料说明"]

    monkeypatch.setattr(publication, "validate_task_execution", lambda *_: (None, job))
    monkeypatch.setattr(
        publication.taozhi_config, "get_settings", lambda: SimpleNamespace(has_llm=False)
    )
    answer = publication.verify_and_finalize(
        {
            "job_id": "job",
            "run_version": 1,
            "question": "资料说明",
            "evidence": [],
            "missing": [],
            "hard_block": True,
            "external_blocked": False,
            "input_level": 1,
            "sources": [],
            "usage": [],
            "model_calls": 0,
            "token_usage": {},
            "degraded": {},
        }
    )
    assert answer["phase"] == RagPhase.ANSWER_FINALIZED.value
