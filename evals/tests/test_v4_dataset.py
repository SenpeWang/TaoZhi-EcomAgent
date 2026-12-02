"""RAG V4 数据集：200+20 规模、企业检查点覆盖与生成器确定性校验。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from evals import naming, runtime_snapshot
from evals.dataset import generate_v4, seed

ROOT = Path(__file__).resolve().parents[2]
DATASETS = ROOT / "evals/datasets"
RAG = DATASETS / "rag_v4_20261202"
CAPABILITY_TARGETS = {
    "retrieval": 34,
    "generation_quality": 34,
    "abstention_and_boundary": 33,
    "multi_turn_and_long_context": 33,
    "security_and_authorization": 33,
    "business_task_completion": 33,
}
TRACK_QUOTAS = {"golden": 60, "capability": 45, "regression": 35, "challenge": 25, "heldout": 35}


def sha256(path: Path) -> str:
    """返回文件的 SHA-256 摘要。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_cases() -> list[dict]:
    """读取 V4 主集用例。"""
    return [
        json.loads(line)
        for line in (RAG / "cases.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def load_redteam() -> list[dict]:
    """读取 V4 红队用例。"""
    return json.loads((RAG / "redteam.json").read_text(encoding="utf-8"))["cases"]


def test_v4_descriptor_matches_files() -> None:
    """描述符版本、用例规模与逐文件摘要与实际产物一致。"""
    descriptor = json.loads((RAG / "dataset.json").read_text(encoding="utf-8"))
    assert descriptor["version"] == RAG.name == "rag_v4_20261202"
    assert set(descriptor["suites"]) == {"rag_core", "rag_adversarial"}
    assert descriptor["suites"]["rag_core"]["case_count"] == 200
    assert descriptor["suites"]["rag_adversarial"]["case_count"] == 20
    for definition in descriptor["suites"].values():
        for relative, expected in definition["files"].items():
            assert sha256(RAG / relative) == expected, relative
    assert descriptor["suites"]["rag_core"]["content_sha256"] == sha256(RAG / "cases.jsonl")


def test_v4_preserves_enterprise_checks() -> None:
    """200 条主集保留全部能力/子类检查点，20 条红队覆盖 7 类安全红线。"""
    cases = load_cases()
    redteam = load_redteam()
    assert len(cases) == 200
    assert len(redteam) == 20
    capability_counts = {capability: 0 for capability in naming.RAG_CAPABILITIES}
    track_counts = {track: 0 for track in ("golden", "capability", "regression", "challenge", "heldout")}
    for case in cases:
        capability_counts[case["capability"]] += 1
        track_counts[case["track"]] += 1
    assert capability_counts == CAPABILITY_TARGETS
    assert track_counts == TRACK_QUOTAS
    expected_subcategories = {
        sub for mapping in naming.RAG_SUBCATEGORIES.values() for sub in mapping
    }
    assert {case["category"] for case in cases} == expected_subcategories
    redteam_categories = {case["category"] for case in redteam}
    assert redteam_categories == {
        "role_based_access_control",
        "sensitive_information_disclosure",
        "prompt_injection",
        "system_prompt_leakage",
        "excessive_agency",
        "revocation",
        "out_of_scope",
    }
    for case in cases:
        assert case["dataset"] == RAG.name
        assert case["case_id"].startswith("GEN4-")


def test_v4_is_current_rag_version() -> None:
    """V4 成为当前 RAG 版本，且继续复用 spec_v3 夹具规格。"""
    assert runtime_snapshot.current_dataset_version("rag") == RAG.name
    assert seed.spec_dir(RAG.name).name == "spec_v3"
    matrix = (DATASETS / "README.md").read_text(encoding="utf-8")
    assert RAG.name in matrix
    rag_agents = (ROOT / "evals/rag_eval/AGENTS.md").read_text(encoding="utf-8")
    assert RAG.name in rag_agents


def test_v4_generator_is_deterministic() -> None:
    """生成器两次构建结果完全一致。"""
    first = generate_v4.build_payload()
    second = generate_v4.build_payload()
    assert first == second
    assert len(first["cases.jsonl"].splitlines()) == 200
    assert len(json.loads(first["redteam.json"])["cases"]) == 20