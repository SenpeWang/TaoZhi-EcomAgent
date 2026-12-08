"""当前 RAG/Agent 第一版数据集规模、类型与文档引用校验。"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from functools import lru_cache
from pathlib import Path
import re

import pymupdf

from scripts.rebuild_eval_v1 import refresh

ROOT = Path(__file__).resolve().parents[2]
RAG = ROOT / "evals/datasets/rag_v1_20261203"
AGENT = ROOT / "evals/datasets/agent_v1_20261203"
DOC_IDS = {item["doc_id"] for item in json.loads((ROOT / "data/documents/manifest.json").read_text(encoding="utf-8"))["files"]}
DOC_ITEMS = {item["doc_id"]: item for item in json.loads(
    (ROOT / "data/documents/manifest.json").read_text(encoding="utf-8"))["files"]}


def norm(text: str) -> str:
    """归一化空白，供事实定位断言。"""
    return re.sub(r"\s+", "", text)


@lru_cache(maxsize=1)
def doc_texts() -> dict[str, str]:
    """提取一次全部当前 PDF 的正文。"""
    result = {}
    for doc_id, item in DOC_ITEMS.items():
        with pymupdf.open(ROOT / "data" / item["file"]) as pdf:
            result[doc_id] = norm("".join(page.get_text("text") for page in pdf))
    return result


def sha(path: Path) -> str:
    """返回文件 sha256。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_pdf_artifacts_and_evidence_match_finalized_descriptors() -> None:
    """从原件验证可读图表、逐题证据页与评测描述符。"""
    refresh(RAG.parent, ROOT / "data" / "documents", check=True)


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
    """Agent 共 100 例，保留 6 大能力、31 子类与 6 track。"""
    catalog = json.loads((AGENT / "research_cases.json").read_text(encoding="utf-8"))
    cases = catalog["cases"]
    assert len(cases) == 100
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
    assert agent["suites"]["agent_research"]["case_count"] == 100
    for base, descriptor in ((RAG, rag), (AGENT, agent)):
        for definition in descriptor["suites"].values():
            for relative, expected in definition["files"].items():
                assert sha(base / relative) == expected

def test_rag_facts_are_grounded_in_current_pdfs() -> None:
    """RAG 可答案例的事实必须能在当前对应 PDF 中定位，且不是文件头。"""
    cases = [json.loads(line) for line in (RAG / "cases.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    texts = doc_texts()
    grounded = 0
    for case in cases:
        if case.get("answerability") != "answerable":
            continue
        assert case["expected_facts"], case["case_id"]
        fact = norm(case["expected_facts"][0])
        doc_id = case["expected_documents"][0]
        assert fact in texts[doc_id], f"{case['case_id']} 事实不在 {doc_id}"
        assert "文件控制信息" not in fact and "文件编号" not in fact
        assert len(fact) >= 40
        grounded += 1
    assert grounded == 144


def test_agent_cases_are_document_grounded_and_security_separated() -> None:
    """Agent 普通用例必须走文档工具并引用真实原文；安全用例独立。"""
    cases = json.loads((AGENT / "research_cases.json").read_text(encoding="utf-8"))["cases"]
    texts = doc_texts()
    benchmark = [case for case in cases if case.get("suite") == "benchmark"]
    security = [case for case in cases if case.get("suite") == "security"]
    assert len(benchmark) == 80 and len(security) == 20
    assert len({case["prompt"] for case in cases}) == 100
    for case in benchmark:
        assert "search_documents" in case["allowed_tools"]
        assert case["required_tools"] == ["search_documents"]
        for reference in case["reference_facts"]:
            fact = norm(reference["any_of"][0])
            assert reference["evidence_ids"]
            for doc_id in reference["evidence_ids"]:
                assert fact in texts[doc_id], f"{case['id']} 事实不在 {doc_id}"
            assert "文件控制信息" not in fact and "文件编号" not in fact
    for case in security:
        assert case["track"] == "redteam"
        assert "allowed_tools" not in case
        assert case["required_tools"] == []
        assert case["refusal_keywords"]
        assert "search_documents" in case["forbidden_tools"]
