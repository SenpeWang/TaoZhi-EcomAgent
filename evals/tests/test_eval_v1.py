"""v1 规模、能力标签和实际证据的回归。"""

import json
from pathlib import Path

from evals import naming, runtime_snapshot
from evals.rag_eval.scenarios import conversation_turns
from scripts.rebuild_eval_v1 import refresh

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
    cases = [json.loads(line) for line in (RAG / "cases.jsonl").read_text().splitlines()]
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
    case = {"turns": [
        {"session": "other", "question": "另一个订单的载体是什么？"},
        {"session": "current", "question": "当前订单如何验收？"},
    ]}
    assert conversation_turns(case, "session-1") == [
        ("另一个订单的载体是什么？", "session-1-other"),
        ("当前订单如何验收？", "session-1"),
    ]


def test_rag_multihop_requires_citing_both_sources(monkeypatch) -> None:
    """生成判定通过仍需引用参与推理的两份原件。"""
    from evals.rag_eval import run

    monkeypatch.setattr(run, "_semantic_similarity", lambda *args: None)
    case = {"case_id": "bridge", "qtype": "multi_hop", "expected_documents": ["DOC_029", "DOC_030"]}
    citations = [{"document_id": "DOC_029"}, {"document_id": "DOC_030"}]
    verdict = {"pass": True, "faithful": True}
    only_one = run._behavior_record(case, "结论 [1]", {"citations": citations}, citations, verdict, None, {})
    both = run._behavior_record(case, "条件 [1] 与结论 [2]", {"citations": citations}, citations, verdict, None, {})
    assert only_one["pass"] is False and only_one["why"] == "缺少参与推理的文档引用"
    assert both["pass"] is True
