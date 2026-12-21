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
        """模拟 Ragas EvaluationResult 返回对象。"""

        def __init__(self, rows: list[dict[str, float]]) -> None:
            self.scores = rows

    def _fake_evaluate(*, dataset, metrics, llm=None, embeddings=None):
        """模拟 ragas.evaluate 返回含 NaN 与列别名的逐例分值。"""
        captured["columns"] = list(dataset.column_names)
        captured["metric_count"] = len(metrics)
        return _StubResult(
            [
                {
                    "faithfulness": 0.95,
                    "answer_relevancy": 0.9,
                    "llm_context_precision_with_reference": 0.8,
                    "context_recall": 0.88,
                },
                {
                    "faithfulness": 0.85,
                    "answer_relevancy": 0.7,
                    "llm_context_precision_with_reference": float("nan"),
                    "context_recall": 0.72,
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
    assert captured["metric_count"] == 4
    assert out["n"] == 2
    assert out["per_case"][0] == {
        "faithfulness": 0.95,
        "answer_relevance": 0.9,
        "context_precision": 0.8,
        "context_recall": 0.88,
    }
    assert out["per_case"][1]["faithfulness"] == 0.85
    assert out["per_case"][1]["answer_relevance"] == 0.7
    assert out["per_case"][1]["context_precision"] is None
    assert out["per_case"][1]["context_recall"] == 0.72

    assert out["summary"]["faithfulness"]["n"] == 2
    assert out["summary"]["faithfulness"]["mean"] == pytest.approx(0.9)
    assert out["summary"]["answer_relevance"]["n"] == 2
    assert out["summary"]["answer_relevance"]["mean"] == pytest.approx(0.8)
    assert out["summary"]["context_precision"]["n"] == 1
    assert out["summary"]["context_precision"]["mean"] == pytest.approx(0.8)
    assert out["summary"]["context_recall"]["n"] == 2
    assert out["summary"]["context_recall"]["mean"] == pytest.approx(0.8)
    assert not math.isnan(out["summary"]["context_precision"]["mean"])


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
    assert len(ragas_metrics) == 4
    assert ragas_metrics[1].strictness == 1
    eval_ds = EvaluationDataset.from_list(convert_v1_to_v2_dataset(dataset).to_list())
    validate_required_columns(eval_ds, ragas_metrics)
    validate_supported_metrics(eval_ds, ragas_metrics)


def test_ragas_token_callback_records_observability_and_summary() -> None:
    """验证 Ragas Token 回调能提取两种返回格式的用量并同步计入全局观测账本。"""
    from evals.rag_eval.ragas_eval import _RagasTokenCallbackHandler
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, LLMResult

    from taozhi.domain import observability as obs_metrics

    before = obs_metrics.token_usage()
    handler = _RagasTokenCallbackHandler(tier="fast", record_observability=True)
    handler.on_llm_end(
        LLMResult(
            generations=[[]],
            llm_output={"token_usage": {"prompt_tokens": 120, "completion_tokens": 30}},
        )
    )
    handler.on_llm_end(
        LLMResult(
            generations=[
                [
                    ChatGeneration(
                        message=AIMessage(
                            content="ok",
                            usage_metadata={
                                "input_tokens": 80,
                                "output_tokens": 20,
                                "total_tokens": 100,
                            },
                        )
                    )
                ]
            ]
        )
    )
    summary = handler.summary()
    after = obs_metrics.token_usage()
    assert summary["prompt_tokens"] == 200
    assert summary["completion_tokens"] == 50
    assert summary["total_tokens"] == 250
    assert summary["llm_calls"] == 2
    assert summary["cost_usd"] > 0
    assert int(after["prompt_tokens"] - before["prompt_tokens"]) == 200
    assert int(after["completion_tokens"] - before["completion_tokens"]) == 50
    assert int(after["total_tokens"] - before["total_tokens"]) == 250


def test_evaluate_with_ragas_invokes_ragas_with_token_callback(monkeypatch) -> None:
    """验证默认调用 ragas.evaluate 时透传回调并汇总返回 Judge Token 消耗。"""
    from evals.rag_eval import ragas_eval
    from langchain_core.outputs import LLMResult

    class _StubResult:
        """模拟带评分列表的评估结果。"""

        scores = [
            {
                "faithfulness": 0.92,
                "answer_relevancy": 0.9,
                "llm_context_precision_with_reference": 0.85,
                "context_recall": 0.88,
            }
        ]

    def _stub_ragas_evaluate(
        *, dataset, metrics, llm=None, embeddings=None, callbacks=None, show_progress=False
    ):
        """模拟 ragas.evaluate 并触发回调写入 Token 统计。"""
        assert callbacks and len(callbacks) == 1
        callbacks[0].on_llm_end(
            LLMResult(
                generations=[[]],
                llm_output={"token_usage": {"prompt_tokens": 50, "completion_tokens": 15}},
            )
        )
        return _StubResult()

    monkeypatch.setattr(ragas_eval, "ragas_evaluate", _stub_ragas_evaluate)
    monkeypatch.setattr(ragas_eval, "build_ragas_llm", lambda: object())
    monkeypatch.setattr(ragas_eval, "build_ragas_embeddings", lambda: object())
    out = ragas_eval.evaluate_with_ragas(
        [{"question": "Q", "contexts": ["C"], "answer": "A", "ground_truth": "G"}]
    )
    assert out["token_usage"]["total_tokens"] == 65
    assert out["token_usage"]["llm_calls"] == 1
    assert out["summary"]["faithfulness"]["mean"] == pytest.approx(0.92)


def test_resolve_endpoint_uses_catalog_priority() -> None:
    """验证 _resolve_endpoint 按 catalog 优先级挑选首个可用端点。"""
    from types import SimpleNamespace

    from evals.rag_eval.ragas_eval import _resolve_endpoint

    settings = SimpleNamespace(
        model="sensenova-6.9-flash",
        bailian_base_url="https://bailian.example/v1/",
        bailian_api_key="k-bailian",
        bailian_model="deepseek-v4.1-flash",
        base_url="https://cn.example/v1",
        api_key="k-cn",
    )
    endpoint = _resolve_endpoint(settings)
    assert (endpoint.base_url, endpoint.api_key, endpoint.model_id) == (
        "https://bailian.example/v1",
        "k-bailian",
        "deepseek-v4.1-flash",
    )

    fallback_settings = SimpleNamespace(
        model="sensenova-6.9-flash",
        bailian_base_url="https://bailian.example/v1",
        bailian_api_key="",
        base_url="https://cn.example/v1/",
        api_key="k-cn",
    )
    fallback = _resolve_endpoint(fallback_settings)
    assert (fallback.base_url, fallback.api_key, fallback.model_id) == (
        "https://cn.example/v1",
        "k-cn",
        "sensenova-6.9-flash",
    )


def test_build_ragas_llm_reads_settings_via_model_runtime(monkeypatch) -> None:
    """缺省调用 build_ragas_llm 应经 get_settings/ModelRuntime 解析凭据而非 load_config。"""
    from types import SimpleNamespace

    from evals.rag_eval import ragas_eval

    from taozhi import config as taozhi_config

    fake_settings = SimpleNamespace(
        model="sensenova-6.9-flash",
        bailian_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1/",
        bailian_api_key="ragas-live-key",
        bailian_model="deepseek-v4.1-flash",
        llm_timeout=35.0,
    )
    monkeypatch.setattr(taozhi_config, "get_settings", lambda: fake_settings)
    captured: dict[str, object] = {}

    class _FakeChat:
        """收集 ChatOpenAI 构造参数的桩对象。"""

        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(ragas_eval, "ChatOpenAI", _FakeChat)
    monkeypatch.setattr(ragas_eval, "LangchainLLMWrapper", lambda llm: llm)
    ragas_eval.build_ragas_llm()
    assert captured["api_key"] == "ragas-live-key"
    assert captured["base_url"] == "https://dashscope.aliyuncs.com/compatible-mode/v1"
    assert captured["model"] == "deepseek-v4.1-flash"
    assert captured["timeout"] == 35.0
    assert captured["extra_body"] == {"enable_thinking": False}
