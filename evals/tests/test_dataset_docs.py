"""评测数据集文档路由与版本同步的回归测试。"""
from pathlib import Path

from evals import runtime_snapshot

ROOT = Path(__file__).resolve().parents[2]
DATASETS = ROOT / "evals/datasets"


def test_dataset_docs_route_exists():
    """根 AGENTS 必须把模型路由到数据集规则。"""
    root = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "evals/datasets/AGENTS.md" in root
    assert "evals/datasets/VERSIONING.md" in root
    for name in ("AGENTS.md", "VERSIONING.md", "README.md", "REVIEW.md"):
        assert (DATASETS / name).is_file(), name


def test_minor_version_policy_is_explicit():
    """次版本（minor）规则必须明确只保存 track 覆盖，不复制用例。"""
    agents = (DATASETS / "AGENTS.md").read_text(encoding="utf-8")
    versioning = (DATASETS / "VERSIONING.md").read_text(encoding="utf-8")
    for text in (agents, versioning):
        assert "track_overrides.json" in text
        assert "不复制" in text or "禁止" in text


def test_current_versions_are_documented():
    """当前 Agent/RAG 版本必须出现在数据集矩阵与体系 AGENTS 中。"""
    matrix = (DATASETS / "README.md").read_text(encoding="utf-8")
    agent = runtime_snapshot.current_dataset_version("agent")
    rag = runtime_snapshot.current_dataset_version("rag")
    assert agent in matrix
    assert rag in matrix
    agent_guard = (ROOT / "evals/agent_eval/AGENTS.md").read_text(encoding="utf-8")
    rag_guard = (ROOT / "evals/rag_eval/AGENTS.md").read_text(encoding="utf-8")
    assert agent in agent_guard
    assert rag in rag_guard