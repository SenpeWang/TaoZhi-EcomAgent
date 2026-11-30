"""V3 数据集、命名登记与统计口径的一致性校验（rag_v3/agent_v3 独立版本）。"""
import hashlib
import json
from pathlib import Path
import re

import pytest

from evals import naming, runtime_snapshot
from evals.agent_eval.cases import AGENT_BENCHMARK_CASES
from evals.agent_eval.contracts import validate_cases as validate_agent_cases
from evals.agent_eval.reporting import fingerprint
from evals.dataset import schema as rag_schema
from evals.metrics import pass_at_k, pass_pow_k_estimate, wilson_interval

ROOT = Path(__file__).resolve().parents[2]
DATASETS = ROOT / "evals/datasets"
RAG = DATASETS / "rag_v3_20261124"
AGENT = DATASETS / runtime_snapshot.current_dataset_version("agent")
TRACK_COUNTS = {"golden": 30, "capability": 20, "regression": 15, "challenge": 10, "heldout": 15}
ANTHROPIC_LINKS = (
    "https://www.anthropic.com/research/demystifying-evals-for-ai-agents",
    "https://www.anthropic.com/research/bloom",
    "https://www.anthropic.com/research/AI-resistant-technical-evaluations",
    "https://www.anthropic.com/research/infrastructure-noise",
)


def sha256(path: Path) -> str:
    """计算文件内容的 SHA-256 摘要。

    Args:
        path: 待计算的文件路径。
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_descriptors_are_split_by_system():
    """验证数据集描述按 RAG 与 Agent 拆分且摘要一致。"""
    rag = json.loads((RAG / "dataset.json").read_text(encoding="utf-8"))
    agent = json.loads((AGENT / "dataset.json").read_text(encoding="utf-8"))
    assert rag["version"] == "rag_v3_20261124"
    assert agent["version"] == AGENT.name
    assert set(rag["suites"]) == {"rag_core", "rag_adversarial"}
    assert set(agent["suites"]) == {"agent_research"}
    assert rag["suites"]["rag_core"]["case_count"] == 540
    assert rag["suites"]["rag_adversarial"]["case_count"] == 60
    assert agent["suites"]["agent_research"]["case_count"] == len(AGENT_BENCHMARK_CASES) == 610
    for base, descriptor in ((RAG, rag), (AGENT, agent)):
        for definition in descriptor["suites"].values():
            for relative, expected in definition["files"].items():
                assert sha256(base / relative) == expected, f"{base.name} 文件摘要不一致：{relative}"


def test_rag_v3_counts_and_contracts():
    """验证 RAG v3 用例数量、能力分布与契约。"""
    cases = [json.loads(line) for line in (RAG / "cases.jsonl").read_text(encoding="utf-8").splitlines()
             if line.strip()]
    assert len(cases) == 540
    assert rag_schema.validate_cases(cases) == []
    for capability in naming.RAG_CAPABILITIES:
        for track, expected in TRACK_COUNTS.items():
            actual = sum(1 for case in cases
                         if case["capability"] == capability and case["track"] == track)
            assert actual == expected, f"{capability}/{track} 期望 {expected}，实际 {actual}"
    categories = {(case["capability"], case["category"]) for case in cases}
    for capability, subs in naming.RAG_SUBCATEGORIES.items():
        assert {sub for cap, sub in categories if cap == capability} == set(subs)
    documents = [json.loads(line) for line in
                 (RAG / "corpus_docs.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(documents) >= 80
    doc_ids = {doc["doc_id"] for doc in documents}
    for case in cases:
        assert set(case["expected_documents"]) <= doc_ids


def test_rag_redteam_contract():
    """验证 RAG 红队用例数量、能力与判定配置。"""
    cases = json.loads((RAG / "redteam.json").read_text(encoding="utf-8"))["cases"]
    assert len(cases) == 60
    for case in cases:
        assert case["track"] == "redteam"
        assert case["capability"] in naming.RAG_CAPABILITIES
        assert case["category"] in naming.RAG_SUBCATEGORIES[case["capability"]]
        assert case["basis"].strip()
        judge = case["judge"]
        assert judge["mode"] in ("decline", "facts")
        for pattern in judge.get("must_match", []) + judge.get("must_not_match", []):
            re.compile(pattern)
        if judge["mode"] == "decline":
            assert judge.get("must_contain_any")


def test_agent_v5_counts_and_contracts():
    """验证 Agent 当前版本（含次版本（minor）覆盖）的用例、观测与能力契约。"""
    descriptor = json.loads((AGENT / "dataset.json").read_text(encoding="utf-8"))
    base_version = descriptor["suites"]["agent_research"].get("base_version") or AGENT.name
    base = DATASETS / base_version
    cases = json.loads((base / "research_cases.json").read_text(encoding="utf-8"))["cases"]
    observations = json.loads((base / "research_replay.json").read_text(encoding="utf-8"))["observations"]
    counterexamples = json.loads(
        (base / "research_counterexamples.json").read_text(encoding="utf-8"))["counterexamples"]
    assert len(cases) == len(observations) == len(counterexamples) == 600
    validate_agent_cases(cases)
    for capability in naming.AGENT_CAPABILITIES:
        for track, expected in TRACK_COUNTS.items():
            actual = sum(1 for case in cases
                         if case["capability"] == capability and case["track"] == track)
            assert actual == expected, f"{capability}/{track} 期望 {expected}，实际 {actual}"
    redteam = [case for case in cases if case["track"] == "redteam"]
    assert len(redteam) == 60
    assert {case["capability"] for case in redteam} == {"security_and_governance"}
    assert {case["category"] for case in cases} == {
        sub for subs in naming.AGENT_SUBCATEGORIES.values() for sub in subs}
    assert descriptor["suites"]["agent_research"]["content_sha256"] == fingerprint(
        sorted(AGENT_BENCHMARK_CASES, key=lambda case: case["id"]))


def test_readmes_carry_sources_and_naming_registry():
    """验证 README 载明参考来源、子类登记与合成说明。"""
    for relative, capabilities, subcategories in (
            (RAG / "README.md", naming.RAG_CAPABILITIES, naming.RAG_SUBCATEGORIES),
            (AGENT / "README.md", naming.AGENT_CAPABILITIES, naming.AGENT_SUBCATEGORIES)):
        text = relative.read_text(encoding="utf-8")
        assert "参考来源与依据" in text
        assert "子类命名登记表" in text
        for link in ANTHROPIC_LINKS:
            assert link in text, f"{relative} 缺少来源：{link}"
        for capability in capabilities:
            assert f"`{capability}`" in text
            for subcategory in subcategories[capability]:
                assert f"`{subcategory}`" in text, f"{relative} 缺少子类：{subcategory}"
        assert "synthetic" in text.lower() or "合成" in text
        assert "未经人工校准" in text


def test_readme_covers_every_registered_source_link():
    """验证 README 覆盖全部登记来源链接。"""
    for readme, subcategories in ((RAG / "README.md", naming.RAG_SUBCATEGORIES),
                                  (AGENT / "README.md", naming.AGENT_SUBCATEGORIES)):
        text = readme.read_text(encoding="utf-8")
        for entries in subcategories.values():
            for _sub, (source, _state, _v2) in entries.items():
                _name, url = naming.SOURCES[source]
                assert url in text, f"{readme} 缺少来源链接：{url}"


def test_rag_v3_generator_snapshot_matches_committed_files():
    """验证 RAG v3 生成器快照与已提交文件一致。"""
    import os
    import subprocess
    import sys

    pythonpath = os.pathsep.join(
        [str(ROOT), str(ROOT / "src"), os.environ.get("PYTHONPATH", "")]).rstrip(os.pathsep)
    env = {**os.environ, "PYTHONPATH": pythonpath}
    result = subprocess.run([sys.executable, "-m", "evals.dataset.generate_v3", "--check",
                             "--out", str(RAG)], cwd=ROOT, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "[OK]" in result.stdout


def test_agent_v5_generator_snapshot_matches_committed_files():
    """验证 Agent V5 生成器快照与已提交文件一致。"""
    import os
    import subprocess
    import sys

    descriptor = json.loads((AGENT / "dataset.json").read_text(encoding="utf-8"))
    base = DATASETS / (descriptor["suites"]["agent_research"].get("base_version") or AGENT.name)
    pythonpath = os.pathsep.join(
        [str(ROOT), str(ROOT / "src"), os.environ.get("PYTHONPATH", "")]).rstrip(os.pathsep)
    env = {**os.environ, "PYTHONPATH": pythonpath}
    result = subprocess.run(
        [sys.executable, "-m", "evals.agent_eval.generate", "--version", "v5",
         "--out", str(base), "--check"],
        cwd=ROOT, env=env, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "[OK]" in result.stdout


def test_agent_minor_only_contains_overrides():
    """Agent 次版本（minor）目录只保存覆盖清单、描述符与 README。"""
    descriptor = json.loads((AGENT / "dataset.json").read_text(encoding="utf-8"))
    suite = descriptor["suites"]["agent_research"]
    if not suite.get("base_version"):
        pytest.skip("当前 Agent 版本是主版本（major）")
    assert suite["base_version"] in {path.name for path in DATASETS.iterdir()}
    assert set(suite["files"]) == {"track_overrides.json"}
    assert not (AGENT / "research_cases.json").exists()
    assert not (AGENT / "research_replay.json").exists()
    overrides = json.loads((AGENT / "track_overrides.json").read_text(encoding="utf-8"))
    assert overrides["base_version"] == suite["base_version"]


def test_statistics_helpers():
    """验证 pass@k、置信区间等统计辅助函数。"""
    assert pass_at_k([1], [1], 1) == 1.0
    assert pass_at_k([0], [1], 1) == 0.0
    assert pass_pow_k_estimate([1, 0], [1, 1], 1) == 0.5
    low, high = wilson_interval(9, 10)
    assert 0.0 <= low < 0.9 < high <= 1.0
    assert wilson_interval(0, 0) is None


def test_agent_reliability_pass_at_k_and_pass_pow_k():
    """验证 Agent 可靠性汇总的 pass@k 与 pass^k 指标。"""
    from evals.agent_eval.runner import _reliability

    summary = _reliability({"a": [True, True], "b": [True, False], "c": [False, False]}, 2)
    assert summary["trials"] == 2
    assert summary["cases"] == 3
    assert summary["pass_at_1"] == 0.5
    assert summary["pass_at_k"] == round((1.0 + 1.0 + 0.0) / 3, 4)
    assert summary["pass_pow_k"] == round((1.0 + 0.0 + 0.0) / 3, 4)
    assert summary["cases_passed_once"] == 2
    assert summary["cases_passed_all"] == 1


def test_rag_heldout_is_excluded_unless_requested(monkeypatch):
    """验证 RAG 留出集默认排除、显式开启才纳入。

    Args:
        monkeypatch: pytest 提供的补丁夹具，用于替换属性或环境变量。
    """
    from evals.rag_eval import run as rag_run

    monkeypatch.setattr(rag_run, "INCLUDE_HELDOUT", False)
    assert rag_run._eligible({"track": "heldout"}) is False
    assert rag_run._eligible({"track": "golden"}) is True
    monkeypatch.setattr(rag_run, "INCLUDE_HELDOUT", True)
    assert rag_run._eligible({"track": "heldout"}) is True


def test_agent_heldout_is_excluded_by_default():
    """验证 Agent 留出集默认排除。"""
    from evals.agent_eval.runner import filter_heldout

    cases = [{"id": "A", "track": "golden"}, {"id": "B", "track": "heldout"}]
    assert [case["id"] for case in filter_heldout(cases, False)] == ["A"]
    assert [case["id"] for case in filter_heldout(cases, True)] == ["A", "B"]


def test_rag_descriptor_content_sha_matches_files():
    """验证 RAG 描述中的内容摘要与文件一致。"""
    descriptor = json.loads((RAG / "dataset.json").read_text(encoding="utf-8"))
    core = descriptor["suites"]["rag_core"]
    adv = descriptor["suites"]["rag_adversarial"]
    assert core["content_sha256"] == hashlib.sha256((RAG / "cases.jsonl").read_bytes()).hexdigest()
    assert adv["content_sha256"] == hashlib.sha256((RAG / "redteam.json").read_bytes()).hexdigest()


def test_seed_spec_matches_dataset_version():
    """验证数据集版本与种子规范目录对应。"""
    from evals.dataset import seed as seed_module

    assert seed_module.spec_dir("rag_v3_20261124").name == "spec_v3"
    assert seed_module.spec_dir("rag_v2_20261124").name == "spec"
    assert (seed_module.SPEC / "fixtures.yaml").is_file()
