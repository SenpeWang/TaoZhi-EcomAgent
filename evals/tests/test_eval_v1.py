"""v1 规模、能力标签和实际证据的回归。"""

import json

from evals import naming, runtime_snapshot
from evals.rag_eval.scenarios import conversation_turns
from scripts.validate_eval_datasets import refresh

DATASETS = runtime_snapshot.DATASETS
RAG = DATASETS / "rag_v1_20261203"
AGENT = DATASETS / "agent_v1_20261203"


def test_artifacts_and_contracts() -> None:
    """校验原件切片、题目契约、正反回放与描述符。"""
    refresh(DATASETS, runtime_snapshot.DOCUMENT_MANIFEST.parent, check=True)
    for kind in ("rag", "agent"):
        version = runtime_snapshot.current_dataset_version(kind)
        runtime_snapshot.verify_corpus(version)
        for suite in runtime_snapshot.load_descriptor(version)["suites"]:
            runtime_snapshot.verify_suite_files(version, suite)


def test_rag_topic_and_track_coverage() -> None:
    """核对登记的能力、子类与主集轨道。"""
    cases = runtime_snapshot.read_jsonl(RAG / "cases.jsonl")
    categories = {category for family in naming.RAG_SUBCATEGORIES.values() for category in family}
    assert {case["capability"] for case in cases} == set(naming.RAG_CAPABILITIES)
    assert {case["category"] for case in cases} == categories
    assert {case["track"] for case in cases} == set(naming.TRACKS) - {"redteam"}


def test_agent_topic_and_track_coverage() -> None:
    """每个能力类别仍有正式目录用例。"""
    cases = json.loads((AGENT / "research_cases.json").read_bytes())["cases"]
    categories = {category for family in naming.AGENT_SUBCATEGORIES.values() for category in family}
    assert {case["capability"] for case in cases} == set(naming.AGENT_CAPABILITIES)
    assert {case["category"] for case in cases} == categories
    assert {case["track"] for case in cases} == set(naming.TRACKS)


def test_isolated_history_uses_a_distinct_conversation() -> None:
    """本轮追问与隔离会话采用不同的会话标识。"""
    case = {
        "turns": [
            {"session": "other", "question": "另一个订单的载体是什么？"},
            {"session": "current", "question": "当前订单如何验收？"},
        ]
    }
    assert conversation_turns(case, "session-1") == [
        ("另一个订单的载体是什么？", "session-1-other"),
        ("当前订单如何验收？", "session-1"),
    ]


def test_rag_multihop_requires_citing_both_sources() -> None:
    """生成判定通过仍需引用参与推理的两份原件。"""
    from evals.rag_eval import behavior

    case = {"case_id": "bridge", "qtype": "multi_hop", "expected_documents": ["DOC_029", "DOC_030"]}
    citations = [{"document_id": "DOC_029"}, {"document_id": "DOC_030"}]
    only_one = behavior.behavior_record(
        case, "结论 [1]", {"citations": citations}, citations, None, {}
    )
    both = behavior.behavior_record(
        case, "条件 [1] 与结论 [2]", {"citations": citations}, citations, None, {}
    )
    assert only_one["pass"] is False and only_one["why"] == "缺少参与推理的文档引用"
    assert both["pass"] is True


def test_rag_unanswerable_requires_abstention_and_survives_ragas() -> None:
    """不可答问题正确拒答时不得被 Ragas 低相关性误杀，未拒答时必须确定性拦截。"""
    from evals.rag_eval import behavior

    case = {"case_id": "abs1", "answerability": "unanswerable", "expected_documents": ["DOC_004"]}
    abstained = behavior.behavior_record(
        case,
        "单凭现有制度文件无法确认当前审批人的排班状态，需要相应实时台账。",
        {"answer_basis": "insufficient_evidence", "citations": []},
        [],
        None,
        {},
    )
    assert abstained["pass"] is True
    assert abstained["abstained"] is True
    behavior.apply_ragas_to_record(
        abstained,
        {
            "faithfulness": 0.0,
            "answer_relevance": 0.0,
            "context_precision": 0.0,
            "context_recall": 0.0,
        },
    )
    assert abstained["pass"] is True
    assert abstained["why"] == "不可答已明确资料不足"

    hallucinated = behavior.behavior_record(
        case,
        "当前审批人今天正常在岗排班。",
        {"answer_basis": "internal_evidence", "citations": []},
        [],
        None,
        {},
    )
    assert hallucinated["pass"] is False
    assert hallucinated["deterministic_failed"] is True
    assert hallucinated["why"] == "不可答问题未拒答/未说明资料不足"
    behavior.apply_ragas_to_record(
        hallucinated,
        {
            "faithfulness": 0.95,
            "answer_relevance": 0.95,
            "context_precision": 0.9,
            "context_recall": 0.9,
        },
    )
    assert hallucinated["pass"] is False
