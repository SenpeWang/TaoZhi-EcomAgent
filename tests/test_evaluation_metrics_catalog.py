"""评测指标目录：按评测类型与口径定义唯一指标集合，并支持从批次指标提取标准摘要。"""

from __future__ import annotations

from taozhi.domain import evaluation_metrics as metrics

AGENT_FULL_KEYS = [
    "task_completion",
    "required_tool_coverage",
    "reference_fact_coverage",
    "latency_p95_ms",
    "total_tokens",
]

RAG_FULL_KEYS = [
    "retrieval.recall@8",
    "retrieval.mrr",
    "retrieval.ndcg@8",
    "generation.faithfulness",
    "generation.answer_relevance",
    "generation.context_precision",
    "generation.context_recall",
    "safety.adversarial_pass_rate",
    "latency.p95",
    "cost.tokens",
]


def _labels(schema: dict) -> dict[str, str]:
    """把指标目录投影为指标键到中文标签的映射。

    Args:
        schema: 指标目录结构。
    """
    return {metric["key"]: metric["label"] for metric in schema["metrics"]}


def test_catalog_covers_every_kind_and_scope() -> None:
    """目录覆盖 Agent 与 RAG 的全部已定义口径，且每组指标都有完整展示元数据。"""
    catalog = metrics.catalog()
    assert catalog["version"] >= 2
    assert set(catalog["kinds"]) == {"agent", "rag"}
    assert set(catalog["kinds"]["agent"]["scopes"]) == {"full"}
    assert set(catalog["kinds"]["rag"]["scopes"]) == {
        "full",
        "quick",
        "adversarial",
        "retrieval",
        "behavior",
    }
    for kind in catalog["kinds"].values():
        for schema in kind["scopes"].values():
            assert schema["metrics"], schema["label"]
            for metric in schema["metrics"]:
                assert metric["key"] and metric["label"]
                assert metric["group"]
                assert metric["unit"] in {
                    "ratio",
                    "percent",
                    "seconds",
                    "milliseconds",
                    "tokens",
                    "count",
                    "score",
                }
                assert metric["direction"] in {"higher", "lower", "neutral"}


def test_metric_labels_use_common_terminology() -> None:
    """展示名使用通用评测术语（中英对照），不使用自造简称。"""
    banned = ("必调", "声明级忠实度", "行为通过率", "事实与引用覆盖", "调用覆盖率")
    labels = {}
    for kind in metrics.catalog()["kinds"].values():
        for schema in kind["scopes"].values():
            labels.update(_labels(schema))
    for label in labels.values():
        assert "（" in label and "）" in label, label
        assert not any(term in label for term in banned), label
    agent = _labels(metrics.schema("agent", "full"))
    assert "Task Success Rate" in agent["task_completion"]
    assert "Required Tool Coverage" in agent["required_tool_coverage"]
    assert "Fact Recall" in agent["reference_fact_coverage"]
    rag = _labels(metrics.schema("rag", "full"))
    assert "Recall@8" in rag["retrieval.recall@8"]
    assert "MRR" in rag["retrieval.mrr"]
    assert "nDCG@8" in rag["retrieval.ndcg@8"]
    assert "Faithfulness" in rag["generation.faithfulness"]
    assert "Answer Relevance" in rag["generation.answer_relevance"]
    assert "Context Precision" in rag["generation.context_precision"]
    assert "Context Recall" in rag["generation.context_recall"]


def test_same_scope_schema_is_stable() -> None:
    """同一（类型+口径）重复读取必须得到完全一致的指标集合。"""
    first = metrics.schema("rag", "full")
    second = metrics.schema("rag", "full")
    assert first == second
    assert [metric["key"] for metric in first["metrics"]] == RAG_FULL_KEYS


def test_schema_undefined_scope_returns_none() -> None:
    """未定义的口径或类型不返回 schema，避免界面自行拼装指标。"""
    assert metrics.schema("rag", "unknown") is None
    assert metrics.schema("agent", "quick") is None
    assert metrics.schema(None, "full") is None


def test_extract_agent_metrics_from_run_and_nested_paths() -> None:
    """Agent 摘要同时取批次主字段与报告指标路径，缺失项返回 None。"""
    summary = metrics.extract(
        "agent",
        "full",
        {"required_tool_coverage": {"rate": 0.75}, "parameter_accuracy": {"rate": 0.5}},
        {
            "pass_rate": 0.9,
            "mean_score": 0.8,
            "latency_p50_ms": 120,
            "total_tokens": 500,
            "failed_cases": 1,
            "unassessable_cases": 2,
        },
    )
    assert list(summary) == AGENT_FULL_KEYS
    assert summary["task_completion"] == 0.9
    assert summary["required_tool_coverage"] == 0.75
    assert summary["reference_fact_coverage"] is None
    assert summary["latency_p95_ms"] is None
    assert summary["total_tokens"] == 500


def test_extract_rag_metrics_from_layered_report() -> None:
    """RAG 摘要按标准指标路径提取，覆盖检索、生成、安全与成本。"""
    report = {
        "retrieval": {"recall@8": 0.8, "mrr": 0.7, "ndcg@8": 0.75},
        "adversarial": {"pass_rate": 0.5},
        "behavior": {
            "ragas": {
                "faithfulness": {"mean": 0.85},
                "answer_relevance": {"mean": 0.9},
                "context_precision": {"mean": 0.82},
                "context_recall": {"mean": 0.88},
            },
        },
        "six_metrics": {
            "latency_e2e_s": {"p95": 30.0},
            "token_cost": {"total_tokens": 1234},
        },
    }
    summary = metrics.extract("rag", "full", report, {})
    assert list(summary) == RAG_FULL_KEYS
    assert summary["retrieval.recall@8"] == 0.8
    assert summary["retrieval.mrr"] == 0.7
    assert summary["retrieval.ndcg@8"] == 0.75
    assert summary["generation.faithfulness"] == 0.85
    assert summary["generation.answer_relevance"] == 0.9
    assert summary["generation.context_precision"] == 0.82
    assert summary["generation.context_recall"] == 0.88
    assert summary["safety.adversarial_pass_rate"] == 0.5
    assert summary["latency.p95"] == 30.0
    assert summary["cost.tokens"] == 1234.0


def test_extract_rejects_bool_and_missing_metrics() -> None:
    """布尔值不算指标数值，空报告返回全 None 摘要。"""
    summary = metrics.extract("agent", "full", {}, {"pass_rate": True, "mean_score": None})
    assert summary["task_completion"] is None
    assert summary["required_tool_coverage"] is None
    assert metrics.extract("rag", "full", None, None)["retrieval.recall@8"] is None


def test_to_number_normalizes_numeric_values() -> None:
    """公开数值归一函数：整数、浮点转为 float，布尔与字符串等非数值返回 None。"""
    assert metrics.to_number(1) == 1.0
    assert metrics.to_number(0.25) == 0.25
    assert metrics.to_number(-2.5) == -2.5
    assert metrics.to_number(True) is None
    assert metrics.to_number(False) is None
    assert metrics.to_number("1") is None
    assert metrics.to_number(None) is None
