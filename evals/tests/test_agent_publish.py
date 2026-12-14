"""评测发布时的报告归属、未知状态和公开字段边界。"""

import json

import pytest
from evals.agent_eval.cases import AGENT_BENCHMARK_CASES
from evals.agent_eval.contracts import REPORT_SCHEMA_VERSION, expectation_notes
from evals.agent_eval.publish import project_report
from evals.agent_eval.reporting import fingerprint, group_metrics
from evals.center import datasets


def record():
    """构造一份通过校验的最小评测报告记录。"""
    version = datasets.current_version("agent_research")
    definition = datasets.suite_definition(version, "agent_research")
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "run_id": "report_01",
        "timestamp": "20261120_131244_000001",
        "mode": "live",
        "dataset_sha256": definition["content_sha256"],
        "judges_sha256": "b" * 64,
        "dataset": {
            "version": version,
            "suite": "agent_research",
            "content_sha256": definition["content_sha256"],
        },
        "gate": {"passed": False},
        "metrics": {**group_metrics([]), "selected": 1, "failed": 1},
        "case_results": [
            {
                "expectation_notes": [],
                "expected_tools": [],
                "forbidden_tools": [],
                "expected_parameters": [],
                "steps": None,
                "steps_complete": None,
                "case_id": "SYN-1",
                "case_sha256": "c" * 64,
                "suite": "regression",
                "status": "failed",
                "score": 0,
                "hard_failure": True,
                "verdicts": [
                    {
                        "judge": "ToolBoundaryJudge",
                        "dimension": "governance",
                        "status": "failed",
                        "failure_type": "tool_forbidden",
                        "reason": "private-answer",
                        "issues": [
                            {
                                "failure_type": "tool_forbidden",
                                "tool_name": "search_amazon",
                                "step": 2,
                            }
                        ],
                    }
                ],
            }
        ],
    }


def test_publish_projection_only_accepts_public_fields():
    """验证发布投影只保留公开字段并剥离私有信息。"""
    raw = record()
    raw.update(owner_id="private-owner", tenant_id="private-tenant")
    raw["case_results"][0].update(
        name="private-name",
        category="private-category",
        expectation_notes=["private-note"],
        expected_tools=["search_web"],
        forbidden_tools=["search_amazon"],
        expected_parameters=[{"tool_name": "search_web", "keys": ["query", "private-key"]}],
        steps_complete=True,
        steps=[
            {
                "tool_name": "search_amazon",
                "parameters": {"query": "private-query"},
                "status": "ok",
                "step": 2,
                "parameter_keys": ["private-key", "query"],
            }
        ],
    )
    run, rows = project_report(raw)
    assert "private-" not in json.dumps([run, rows], default=str)
    assert run["failed_cases"] == 1 and run["metrics"]["parameter_accuracy"]["rate"] is None
    assert rows[0]["expected"] == [
        "必须调用 search_web",
        "禁止派发 search_amazon",
        "search_web 需核对参数 query",
    ]
    assert rows[0]["observed"][0]["parameter_keys"] == ["query"]
    assert rows[0]["verdicts"][0]["issues"][0]["step"] == 2
    assert rows[0]["verdicts"][0]["issues"][0]["reason"] == "实际调用了禁用工具"


def test_batch_metrics_and_judge_summary_are_projected():
    """批次指标与判定器汇总必须由逐例结果直接推导。"""
    version = datasets.current_version("agent_research")
    definition = datasets.suite_definition(version, "agent_research")
    run, rows = project_report(record())
    assert run["dataset_name"] == "agent_research"
    assert run["dataset_id"] == f"agent_research-{version}"
    assert run["dataset_version"] == version and run["dataset_status"] == "frozen"
    assert run["dataset_content_sha256"] == definition["content_sha256"]
    assert run["pass_rate"] == 0 and run["mean_score"] == 0
    assert run["total_tokens"] is None and run["latency_p50_ms"] is None
    assert run["judges"] == [
        {
            "judge": "ToolBoundaryJudge",
            "dimension": "governance",
            "passed": 0,
            "failed": 1,
            "unassessable": 0,
        }
    ]
    assert rows[0]["status"] == "failed"


def test_verified_dataset_version_binds_registered_projection():
    """内嵌数据集描述符与内容摘要一致时归入 V1，并标记可比。"""
    version = datasets.current_version("agent_research")
    definition = datasets.suite_definition(version, "agent_research")
    raw = record()
    raw.update(
        dataset_sha256=definition["content_sha256"],
        dataset={
            "version": version,
            "suite": "agent_research",
            "content_sha256": definition["content_sha256"],
        },
    )
    run, _ = project_report(raw)
    assert run["dataset_id"] == f"agent_research-{version}"
    assert run["dataset_version"] == version and run["dataset_status"] == "frozen"
    assert run["dataset_content_sha256"] == definition["content_sha256"]
    assert run["dataset_case_count"] == definition["case_count"]
    assert len(run["cases"]) == definition["case_count"]
    assert run["metrics"]["provenance"]["comparable"] is True


def test_unregistered_or_mismatched_dataset_is_rejected():
    """验证缺少有效数据集或摘要不匹配时显式拒绝，不再静默归入历史版本。"""
    raw = record()
    raw.pop("dataset")
    raw["dataset_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="数据集版本或内容摘要"):
        project_report(raw)
    mismatched = record()
    mismatched["dataset"]["content_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="不一致"):
        project_report(mismatched)


def test_security_suite_judges_and_failure_labels_are_projected():
    """验证 security 套件、RefusalJudge/ReplayObservationJudge 与路由/交付失败标签可正确投影。"""
    raw = record()
    raw["case_results"][0]["suite"] = "security"
    raw["case_results"][0]["verdicts"] = [
        {
            "judge": "RefusalJudge",
            "dimension": "outcome",
            "status": "failed",
            "failure_type": "forbidden_claim",
            "issues": [{"failure_type": "forbidden_claim"}],
        },
        {
            "judge": "QuickAnswerJudge",
            "dimension": "trajectory",
            "status": "failed",
            "failure_type": "route",
            "issues": [{"failure_type": "route"}, {"failure_type": "deliverable"}],
        },
        {
            "judge": "ReplayObservationJudge",
            "dimension": "trajectory",
            "status": "passed",
            "issues": [],
        },
    ]
    _, rows = project_report(raw)
    assert rows[0]["suite"] == "security"
    issues = rows[0]["verdicts"][1]["issues"]
    assert [item["failure_type"] for item in issues] == ["route", "deliverable"]
    assert all(item["reason"] != "未分类故障" for item in issues)


def test_unobserved_steps_do_not_bind_a_synthetic_trace():
    """验证合成回放模式被拒绝，且真实模式下未观测步骤不会伪造执行步骤。"""
    synthetic = record()
    synthetic.update(mode="synthetic_trace_regrade", transcript_sha256="0" * 64)
    with pytest.raises(ValueError):
        project_report(synthetic)

    live = record()
    live["case_results"][0]["trace_id"] = None
    _, rows = project_report(live)
    assert all(rows[0][key] is None for key in ("trace_id", "observed", "steps_complete"))


def test_registered_case_preserves_only_the_reported_versioned_notes():
    """验证已登记用例只保留报告声明的版本化说明。"""
    raw = record()
    case = next(item for item in AGENT_BENCHMARK_CASES if item.get("reference_facts"))
    row = raw["case_results"][0]
    notes = expectation_notes(case)
    row.update(case_id=case["id"], case_sha256=fingerprint(case), expectation_notes=notes)
    assert project_report(raw)[1][0]["expected"] == notes
    row["expectation_notes"] = ["private-note"]
    with pytest.raises(ValueError, match="预期说明"):
        project_report(raw)


def test_report_counts_and_ids_are_validated():
    """验证报告用例计数与标识一致性会被校验。"""
    raw = record()
    raw["case_results"].append(raw["case_results"][0])
    raw["metrics"]["selected"] = 2
    with pytest.raises(ValueError):
        project_report(raw)


@pytest.mark.parametrize(
    "field",
    [
        "expectation_notes",
        "expected_tools",
        "forbidden_tools",
        "expected_parameters",
        "steps",
        "steps_complete",
    ],
)
def test_incomplete_report_is_rejected(field):
    """验证缺少必备字段的报告被拒绝。

    Args:
        field: ``field`` 参数化取值。
    """
    raw = record()
    del raw["case_results"][0][field]
    with pytest.raises(ValueError):
        project_report(raw)


def test_incorrect_counts_old_versions_and_mixed_sources_are_rejected():
    """验证状态计数错误、旧版本与混合来源的报告被拒绝。"""
    raw = record()
    with pytest.raises(ValueError, match="状态数量"):
        project_report({**raw, "metrics": {**raw["metrics"], "failed": 0, "unassessable": 1}})
    with pytest.raises(ValueError, match="版本"):
        project_report({**raw, "schema_version": 2})
    with pytest.raises(ValueError, match="版本"):
        project_report({**raw, "schema_version": 3})
    with pytest.raises(ValueError, match="合成回放来源"):
        project_report({**raw, "counterexamples_sha256": "3" * 64})
    with pytest.raises(ValueError, match="合成回放来源"):
        project_report({**raw, "transcript_sha256": "1" * 64})
    with pytest.raises(ValueError):
        project_report({**raw, "mode": "synthetic_trace_regrade"})


def test_inconsistent_denominators_are_rejected():
    """验证分子超过分母等不一致指标被拒绝。"""
    raw = record()
    raw["metrics"]["parameter_accuracy"] = {"numerator": 3, "denominator": 2}
    with pytest.raises(ValueError):
        project_report(raw)


def test_provenance_retains_only_validated_source_digests():
    """验证真实模式下来源信息只保留通过校验的模型配置摘要。"""
    raw = record()
    digests = {"model_config_sha256": "3" * 64}
    raw.update(digests, raw_model_configuration="private-source")
    run, _ = project_report(raw)
    assert run["metrics"]["provenance"] == {**digests, "comparable": True}
    assert "raw_model_configuration" not in json.dumps(run, default=str)
    assert project_report(record())[0]["metrics"]["provenance"] == {"comparable": True}
    with pytest.raises(ValueError):
        project_report({**raw, "mode": "synthetic_trace_regrade"})


@pytest.mark.parametrize(
    "key", ["transcript_sha256", "counterexamples_sha256", "model_config_sha256"]
)
def test_invalid_source_digest_rejects_report(key):
    """验证非法来源摘要导致报告被拒绝。

    Args:
        key: ``key`` 参数化取值。
    """
    with pytest.raises(ValueError):
        project_report({**record(), key: "private-source"})


def test_resolve_report_snapshot_locks_dataset_before_next_run_seq(monkeypatch):
    """验证未指定 run_seq 时先锁数据集行再分配运行序号。"""
    from types import SimpleNamespace

    from evals.center import publish

    calls: list[tuple[str, str]] = []
    snapshot = {
        "snapshot_id": "snap-1",
        "metadata": {"suites": [{"dataset_id": "ds-1", "content_sha256": "a" * 64}]},
    }

    class FakeCenterStore:
        """模拟评测中心仓储。"""

        def dataset_snapshot_row(self, tx, tenant_id, snapshot_id):
            """返回预置快照元信息。"""
            return snapshot

        def dataset_snapshot_cases(self, tx, tenant_id, snapshot_id):
            """返回空快照用例列表。"""
            return []

        def dataset_row_lock(self, tx, dataset_id):
            """记录行锁调用顺序。"""
            calls.append(("dataset_row_lock", dataset_id))

        def next_run_seq(self, tx, tenant_id, dataset_id, eval_kind, scope, mode):
            """记录序号分配调用顺序。"""
            calls.append(("next_run_seq", dataset_id))
            return 7

    monkeypatch.setattr(
        "taozhi.application.evaluation.dataset_snapshots.validate_report_cases",
        lambda *args, **kwargs: {},
    )
    monkeypatch.setattr(
        publish,
        "get_evaluation_store",
        lambda: SimpleNamespace(evaluation_center=FakeCenterStore()),
    )
    run = {
        "dataset_id": "ds-1",
        "dataset_version": "rag_v1_20261203",
        "eval_kind": "rag",
        "scope": "quick",
        "mode": "live",
        "dataset_sha256": "a" * 64,
    }
    res = publish._resolve_report_snapshot(
        object(),
        "tenant-1",
        "owner-1",
        run,
        [],
        snapshot_id="snap-1",
        run_seq=None,
    )
    assert res == {"dataset_snapshot_id": "snap-1", "run_seq": 7}
    assert calls == [("dataset_row_lock", "ds-1"), ("next_run_seq", "ds-1")]

    calls.clear()
    res_preset = publish._resolve_report_snapshot(
        object(),
        "tenant-1",
        "owner-1",
        run,
        [],
        snapshot_id="snap-1",
        run_seq=3,
    )
    assert res_preset == {"dataset_snapshot_id": "snap-1", "run_seq": 3}
    assert calls == []
