"""Ragas 生成质量评测适配器单元测试。"""
from __future__ import annotations

import math

import pytest

from evals.rag_eval.ragas_eval import (
    RAGAS_METRIC_KEYS,
    build_ragas_dataset,
    build_ragas_metrics,
    evaluate_with_ragas,
)


def test_build_ragas_dataset_prepares_standard_columns() -> None:
    """构造可供 ragas.evaluate 消费的四列数据集并清洗空上下文。"""
    dataset = build_ragas_dataset(
        [
            {
                "question": "商品退货期限是几天？",
                "contexts": ["七天无理由退货规则", ""],
                "answer": "支持七天无理由退货。",
                "ground_truth": "签收后七天内可申请无理由退货。",
            },
            {
                "question": "缺少检索片段的问题",
                "contexts": [],
                "answer": "无相关记录。",
                "ground_truth": "需补充证据。",
            },
        ]
    )
    assert set(dataset.column_names) == {"question", "contexts", "answer", "ground_truth"}
    assert len(dataset) == 2
    assert dataset[0]["contexts"] == ["七天无理由退货规则"]
    assert dataset[1]["contexts"] == [""]


def test_evaluate_with_ragas_handles_empty_samples() -> None:
    """空样本输入直接返回零统计且不触发评估调用。"""
    result = evaluate_with_ragas([])
    assert result["n"] == 0
    assert result["per_case"] == []
    assert set(result["summary"]) == set(RAGAS_METRIC_KEYS)
    for key in RAGAS_METRIC_KEYS:
        assert result["summary"][key] == {"n": 0, "mean": None, "ci95_low": None, "ci95_high": None}


def test_evaluate_with_ragas_normalizes_columns_and_ignores_nan() -> None:
    """兼容 Ragas 原生列名映射，过滤 NaN 分值并汇总统计量。"""
    captured: dict[str, object] = {}

    class _StubResult:
        def __init__(self, rows: list[dict[str, float]]) -> None:
            self.scores = rows

    def _fake_evaluate(*, dataset, metrics, llm=None, embeddings=None):
        captured["columns"] = list(dataset.column_names)
        captured["metric_count"] = len(metrics)
        return _StubResult(
            [
                {
                    "answer_relevancy": 0.9,
                    "nv_context_relevance": 0.8,
                    "faithfulness": 0.95,
                },
                {
                    "answer_relevancy": 0.7,
                    "nv_context_relevance": float("nan"),
                    "faithfulness": 0.85,
                },
            ]
        )

    out = evaluate_with_ragas(
        [
            {
                "question": "Q1",
                "contexts": ["C1"],
                "answer": "A1",
                "ground_truth": "G1",
            },
            {
                "question": "Q2",
                "contexts": ["C2"],
                "answer": "A2",
                "ground_truth": "G2",
            },
        ],
        evaluate_fn=_fake_evaluate,
    )

    assert set(captured["columns"]) == {"question", "contexts", "answer", "ground_truth"}
    assert captured["metric_count"] == 3
    assert out["n"] == 2
    assert out["per_case"][0] == {
        "answer_relevance": 0.9,
        "context_relevance": 0.8,
        "faithfulness": 0.95,
    }
    assert out["per_case"][1]["answer_relevance"] == 0.7
    assert out["per_case"][1]["context_relevance"] is None
    assert out["per_case"][1]["faithfulness"] == 0.85

    assert out["summary"]["answer_relevance"]["n"] == 2
    assert out["summary"]["answer_relevance"]["mean"] == pytest.approx(0.8)
    assert out["summary"]["context_relevance"]["n"] == 1
    assert out["summary"]["context_relevance"]["mean"] == pytest.approx(0.8)
    assert out["summary"]["faithfulness"]["n"] == 2
    assert out["summary"]["faithfulness"]["mean"] == pytest.approx(0.9)
    assert not math.isnan(out["summary"]["context_relevance"]["mean"])


def test_build_ragas_metrics_passes_ragas_dataset_validation() -> None:
    """验证标准 Ragas 指标类离线实例化及四列数据集校验兼容。"""
    from ragas.dataset_schema import EvaluationDataset
    from ragas.utils import convert_v1_to_v2_dataset
    from ragas.validation import validate_required_columns, validate_supported_metrics

    dataset = build_ragas_dataset(
        [
            {
                "question": "质保期多久？",
                "contexts": ["整机提供 12 个月质保。"],
                "answer": "整机提供 12 个月质保。",
                "ground_truth": "12 个月。",
            }
        ]
    )
    ragas_metrics = build_ragas_metrics()
    assert len(ragas_metrics) == 3
    eval_ds = EvaluationDataset.from_list(convert_v1_to_v2_dataset(dataset).to_list())
    validate_required_columns(eval_ds, ragas_metrics)
    validate_supported_metrics(eval_ds, ragas_metrics)
