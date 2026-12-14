"""评测数据集文档路由、版本与当前 PDF 语料绑定的回归测试。"""

from pathlib import Path

from evals import runtime_snapshot

ROOT = Path(__file__).resolve().parents[2]
DATASETS = ROOT / "evals/datasets"


def test_dataset_docs_route_exists():
    """根 AGENTS 必须把模型路由到数据集规则。"""
    root = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "evals/datasets/AGENTS.md" in root
    assert "evals/datasets/VERSIONING.md" in root
    for name in ("AGENTS.md", "VERSIONING.md", "README.md"):
        assert (DATASETS / name).is_file(), name


def test_single_version_policy_is_explicit():
    """文档必须写明只保留第一版、按当前 PDF 生成、agent 不自动扩版本。"""
    agents = (DATASETS / "AGENTS.md").read_text(encoding="utf-8")
    versioning = (DATASETS / "VERSIONING.md").read_text(encoding="utf-8")
    for text in (agents, versioning):
        assert "source_corpus_sha256" in text
        assert "第一版" in text
        assert "不" in text and "v2" in text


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


def test_current_dataset_binds_current_pdf_manifest():
    """当前数据集必须精确绑定 data/documents 的 PDF 清单指纹。"""
    current = runtime_snapshot.corpus_sha256()
    for kind in ("rag", "agent"):
        version = runtime_snapshot.current_dataset_version(kind)
        descriptor = runtime_snapshot.load_descriptor(version)
        assert descriptor["source_corpus_sha256"] == current
        runtime_snapshot.verify_corpus(version)


def test_no_stale_dataset_versions():
    """仓库内每个数据集版本都必须基于当前 PDF，禁止残留旧语料版本。"""
    current = runtime_snapshot.corpus_sha256()
    for version in runtime_snapshot.dataset_versions():
        descriptor = runtime_snapshot.load_descriptor(version)
        assert descriptor["source_corpus_sha256"] == current, version
