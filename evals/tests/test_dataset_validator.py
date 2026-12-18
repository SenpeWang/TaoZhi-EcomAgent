"""版本无关数据集校验器、显式编号与入库投影元数据单元测试。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from evals import runtime_snapshot
from evals.agent_eval.contracts import REPORT_SCHEMA_VERSION
from evals.agent_eval.reporting import group_metrics
from evals.center import datasets, publish, rag_projection
from scripts.validate_eval_datasets import main as validator_main, refresh

from taozhi.domain import evaluation_metrics

DOCUMENTS = runtime_snapshot.DOCUMENT_MANIFEST.parent
RAG_V1_DIR = runtime_snapshot.DATASETS / "rag_v1_20261203"


def _sample_rag_rows(count: int = 2) -> list[dict]:
    """从正式 RAG 数据集读取前几条已锚定语料页码的用例。"""
    return runtime_snapshot.read_jsonl(RAG_V1_DIR / "cases.jsonl")[:count]


def _sample_redteam_payload() -> dict:
    """读取单条 RAG 对抗用例用于合成多版本测试目录。"""
    cases = json.loads((RAG_V1_DIR / "redteam.json").read_text(encoding="utf-8"))["cases"]
    return {"cases": cases[:1]}


def _write_synthetic_rag_version(
    root: Path,
    version: str,
    rows: list[dict],
    *,
    include_corpus_sha: bool = True,
    explicit_dataset_id: str | None = None,
) -> Path:
    """在临时目录写入合成 RAG 版本数据集与描述符。"""
    target = root / version
    target.mkdir(parents=True, exist_ok=True)
    (target / "cases.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    (target / "redteam.json").write_text(
        json.dumps(_sample_redteam_payload(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    core_suite: dict = {
        "eval_kind": "rag",
        "name": "rag_core",
        "description": f"{version} 测试主集",
        "modes": ["live"],
        "scopes": ["full"],
    }
    adv_suite: dict = {
        "eval_kind": "rag",
        "name": "rag_adversarial",
        "description": f"{version} 测试对抗集",
        "modes": ["live"],
        "scopes": ["adversarial", "full"],
    }
    if explicit_dataset_id:
        core_suite["dataset_id"] = explicit_dataset_id
    descriptor: dict = {
        "version": version,
        "created_at": "2026-12-10",
        "suites": {"rag_core": core_suite, "rag_adversarial": adv_suite},
    }
    if include_corpus_sha:
        descriptor["source_corpus_sha256"] = runtime_snapshot.corpus_sha256(
            DOCUMENTS / "manifest.json"
        )
    (target / "dataset.json").write_text(
        json.dumps(descriptor, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return target


def test_validator_supports_multiple_versions_and_generates_dataset_ids(tmp_path: Path) -> None:
    """验证器应支持多版本合成目录并自动写入与校验显式 dataset_id。"""
    rows = _sample_rag_rows(2)
    v1_rows = [
        {**row, "case_id": f"V1-{idx}", "question": f"v1 {row['question']}"}
        for idx, row in enumerate(rows, 1)
    ]
    v2_rows = [
        {**row, "case_id": f"V2-{idx}", "question": f"v2 {row['question']}"}
        for idx, row in enumerate(rows, 1)
    ]

    _write_synthetic_rag_version(tmp_path, "rag_v1", v1_rows, include_corpus_sha=False)
    _write_synthetic_rag_version(
        tmp_path,
        "rag_v2",
        v2_rows,
        include_corpus_sha=False,
        explicit_dataset_id="rag_core-custom-v2",
    )

    refresh(tmp_path, DOCUMENTS, check=False)
    refresh(tmp_path, DOCUMENTS, check=True)

    d1 = json.loads((tmp_path / "rag_v1" / "dataset.json").read_text(encoding="utf-8"))
    d2 = json.loads((tmp_path / "rag_v2" / "dataset.json").read_text(encoding="utf-8"))
    assert d1["suites"]["rag_core"]["dataset_id"] == "rag_core-rag_v1"
    assert d1["suites"]["rag_adversarial"]["dataset_id"] == "rag_adversarial-rag_v1"
    assert d2["suites"]["rag_core"]["dataset_id"] == "rag_core-custom-v2"
    assert d1["source_corpus_sha256"] == runtime_snapshot.corpus_sha256(DOCUMENTS / "manifest.json")


def test_validator_version_filter_and_missing_corpus_sha_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 --version 单版本过滤与缺少 source_corpus_sha256 时在 --check 模式下报错。"""
    rows = _sample_rag_rows(2)
    _write_synthetic_rag_version(tmp_path, "rag_v1", rows, include_corpus_sha=False)
    _write_synthetic_rag_version(tmp_path, "rag_v2", rows, include_corpus_sha=True)

    refresh(tmp_path, DOCUMENTS, check=False, version="rag_v2")
    with pytest.raises(ValueError, match="source_corpus_sha256"):
        refresh(tmp_path, DOCUMENTS, check=True)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "validate_eval_datasets.py",
            "--datasets",
            str(tmp_path),
            "--documents",
            str(DOCUMENTS),
            "--version",
            "rag_v2",
            "--check",
        ],
    )
    validator_main()

    with pytest.raises(ValueError, match="未找到指定版本数据集描述符"):
        refresh(tmp_path, DOCUMENTS, check=True, version="rag_missing")


def test_runtime_snapshot_and_datasets_expose_explicit_id_and_corpus_sha(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 dataset_meta、dataset_id 与 dataset_fields 暴露显式编号、语料指纹和状态。"""
    rag_ver = runtime_snapshot.current_dataset_version("rag")
    meta = runtime_snapshot.dataset_meta("rag_core", rag_ver)
    assert meta["dataset_id"] == f"rag_core-{rag_ver}"
    assert meta["source_corpus_sha256"] == runtime_snapshot.corpus_sha256()

    fields = datasets.dataset_fields(rag_ver, "rag_core")
    assert fields["dataset_id"] == f"rag_core-{rag_ver}"
    assert fields["status"] == "frozen"
    assert fields["source_corpus_sha256"] == runtime_snapshot.corpus_sha256()
    assert len(fields["cases"]) == fields["case_count"]

    rows = _sample_rag_rows(2)
    _write_synthetic_rag_version(
        tmp_path,
        "rag_v2_20261210",
        rows,
        include_corpus_sha=True,
        explicit_dataset_id="explicit-rag-v2-core",
    )
    refresh(tmp_path, DOCUMENTS, check=False)
    monkeypatch.setattr(runtime_snapshot, "DATASETS", tmp_path)

    custom_meta = runtime_snapshot.dataset_meta("rag_core", "rag_v2_20261210")
    assert custom_meta["dataset_id"] == "explicit-rag-v2-core"
    assert custom_meta["source_corpus_sha256"] == runtime_snapshot.corpus_sha256(
        DOCUMENTS / "manifest.json"
    )
    assert datasets.dataset_id("rag_v2_20261210", "rag_core") == "explicit-rag-v2-core"
    with pytest.raises(ValueError):
        datasets.dataset_id("arbitrary_missing_ver", "rag_core")


def test_publish_populates_schema_version_facets_and_metric_scores() -> None:
    """验证 RAG 与 Agent 入库投影包含 metric_schema_version、分面字段与数值指标得分。"""
    rag_ver = runtime_snapshot.current_dataset_version("rag")
    rag_fields = {
        **datasets.dataset_fields(rag_ver, "rag_core"),
        "_verified": True,
        "_catalog_version": rag_ver,
    }
    sample_row = _sample_rag_rows(1)[0]
    rag_raw = {
        "at": "2026-12-10 08:00:00",
        "git": "abc1234",
        "schema_version": 1,
        "retrieval": {
            "per_case": [
                {
                    "case_id": sample_row["case_id"],
                    "question": sample_row["question"],
                    "category": sample_row["category"],
                    "expected_document_ids": sample_row["expected_documents"],
                    "metrics": {"recall@8": 1.0, "mrr": 1.0, "ndcg@8": 0.9},
                    "retrieved": [],
                }
            ],
        },
        "behavior": {
            "pass_rate": 1.0,
            "detail": [
                {
                    "id": sample_row["case_id"],
                    "pass": True,
                    "why": "ok",
                    "ragas": {
                        "faithfulness": 0.94,
                        "answer_relevance": 0.91,
                        "context_precision": 0.85,
                        "context_recall": 0.89,
                    },
                }
            ],
        },
        "six_metrics": {
            "latency_e2e_s": {"p50": 1.2, "p95": 2.4},
            "token_cost": {"total_tokens": 300},
        },
    }
    rag_run, rag_rows = rag_projection.project_rag_report(
        rag_raw,
        "1" * 64,
        rag_fields,
        scope="full",
        mode="live",
        path=Path("20261210_080000-rag.json"),
    )
    assert rag_run["metric_schema_version"] == evaluation_metrics.SCHEMA_VERSION
    assert rag_run["dataset_source_corpus_sha256"] == rag_fields["source_corpus_sha256"]
    assert rag_rows[0]["canonical_case_id"] == sample_row["case_id"]
    assert rag_rows[0]["capability"] == sample_row["capability"]
    assert rag_rows[0]["difficulty"] == sample_row["difficulty"]
    assert rag_rows[0]["track"] == sample_row["track"]
    assert rag_rows[0]["metric_scores"] == {
        "recall@8": 1.0,
        "mrr": 1.0,
        "ndcg@8": 0.9,
    }
    assert rag_rows[1]["metric_scores"] == {
        "faithfulness": 0.94,
        "answer_relevance": 0.91,
        "context_precision": 0.85,
        "context_recall": 0.89,
    }

    agent_ver = runtime_snapshot.current_dataset_version("agent")
    agent_def = datasets.suite_definition(agent_ver, "agent_research")
    agent_raw = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "run_id": "agent_proj_01",
        "timestamp": "20261210_080000_000001",
        "mode": "live",
        "dataset_sha256": agent_def["content_sha256"],
        "judges_sha256": "b" * 64,
        "dataset": {
            "version": agent_ver,
            "suite": "agent_research",
            "content_sha256": agent_def["content_sha256"],
        },
        "gate": {"passed": False},
        "metrics": {**group_metrics([]), "selected": 1, "unassessable": 1},
        "case_results": [
            {
                "case_id": "SYN-UNASSESSABLE",
                "case_sha256": "c" * 64,
                "suite": "regression",
                "status": "unassessable",
                "score": None,
                "hard_failure": False,
                "expectation_notes": [],
                "expected_tools": [],
                "forbidden_tools": [],
                "expected_parameters": [],
                "steps": None,
                "steps_complete": None,
                "verdicts": [],
            }
        ],
    }
    agent_run, agent_rows = publish._agent_report(agent_raw)
    assert agent_run["metric_schema_version"] == evaluation_metrics.SCHEMA_VERSION
    assert agent_run["dataset_source_corpus_sha256"] == runtime_snapshot.corpus_sha256()
    assert agent_rows[0]["canonical_case_id"] == "SYN-UNASSESSABLE"
    assert agent_rows[0]["error_kind"] == "infra"
    assert agent_rows[0]["metric_scores"] == {}
