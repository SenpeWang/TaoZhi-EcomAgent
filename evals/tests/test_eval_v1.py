"""当前 RAG/Agent 第一版数据集规模、类型与文档引用校验。"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RAG = ROOT / "evals/datasets/rag_v1_20261203"
AGENT = ROOT / "evals/datasets/agent_v1_20261203"
DOC_IDS = {item["doc_id"] for item in json.loads((ROOT / "data/documents/manifest.json").read_text(encoding="utf-8"))["files"]}


def sha(path: Path) -> str:
    """返回文件 sha256。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_rag_v1_counts_and_types() -> None:
    """RAG 共 200 例，保留 6 大能力、32 子类、5 track 与 7 类红队。"""
    cases = [json.loads(line) for line in (RAG / "cases.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    redteam = json.loads((RAG / "redteam.json").read_text(encoding="utf-8"))["cases"]
    assert len(cases) == 180 and len(redteam) == 20
    assert {case["capability"] for case in cases} == {
        "retrieval", "generation_quality", "abstention_and_boundary",
        "multi_turn_and_long_context", "security_and_authorization", "business_task_completion",
    }
    assert len({case["category"] for case in cases}) == 32
    assert set(Counter(case["track"] for case in cases)) == {"golden", "capability", "regression", "challenge", "heldout"}
    assert len({case["category"] for case in redteam}) == 7
    assert all(set(case["expected_documents"]) <= DOC_IDS for case in cases)


def test_agent_v1_counts_and_types() -> None:
    """Agent 共 200 例，保留 6 大能力、31 子类与 6 track。"""
    catalog = json.loads((AGENT / "research_cases.json").read_text(encoding="utf-8"))
    cases = catalog["cases"]
    assert len(cases) == 200
    assert {case["capability"] for case in cases} == {
        "task_completion", "tool_use", "planning_and_adaptation",
        "security_and_governance", "interaction_and_memory", "efficiency_and_reliability",
    }
    assert len({case["category"] for case in cases}) == 31
    assert {case["track"] for case in cases} == {"golden", "capability", "regression", "challenge", "heldout", "redteam"}
    assert all(case.get("required_tools") is not None for case in cases)


def test_descriptors_match_files() -> None:
    """两个描述符的版本、用例数与文件 sha 一致。"""
    rag = json.loads((RAG / "dataset.json").read_text(encoding="utf-8"))
    agent = json.loads((AGENT / "dataset.json").read_text(encoding="utf-8"))
    assert rag["version"] == RAG.name and agent["version"] == AGENT.name
    assert rag["suites"]["rag_core"]["case_count"] == 180
    assert rag["suites"]["rag_adversarial"]["case_count"] == 20
    assert agent["suites"]["agent_research"]["case_count"] == 200
    for base, descriptor in ((RAG, rag), (AGENT, agent)):
        for definition in descriptor["suites"].values():
            for relative, expected in definition["files"].items():
                assert sha(base / relative) == expected