"""基于 Ragas 框架的 RAG 生成质量评测适配器。

输入标准四元组（question、contexts、answer、ground_truth），通过 ``ragas.evaluate``
计算三项生成指标：``answer_relevance``、``context_relevance``、``faithfulness``。
"""
from __future__ import annotations

import math
from typing import Any, Callable, Mapping, Sequence

from datasets import Dataset
from langchain_core.embeddings import Embeddings
from langchain_openai import ChatOpenAI
from ragas import evaluate as ragas_evaluate
from ragas.embeddings.base import LangchainEmbeddingsWrapper
from ragas.llms.base import LangchainLLMWrapper
from ragas.metrics._answer_relevance import ResponseRelevancy
from ragas.metrics._faithfulness import Faithfulness
from ragas.metrics._nv_metrics import ContextRelevance

from evals import metrics
from taozhi.config import load_config
from taozhi.infrastructure.knowledge.embedding import encode_passages, encode_query

RAGAS_METRIC_KEYS: tuple[str, ...] = (
    "answer_relevance",
    "context_relevance",
    "faithfulness",
)

_COLUMN_ALIASES: dict[str, str] = {
    "answer_relevance": "answer_relevance",
    "answer_relevancy": "answer_relevance",
    "response_relevancy": "answer_relevance",
    "context_relevance": "context_relevance",
    "context_relevancy": "context_relevance",
    "nv_context_relevance": "context_relevance",
    "faithfulness": "faithfulness",
}


class _LocalRagasEmbeddings(Embeddings):
    """将本地 BGE 向量服务适配为 Ragas 可调用的 Embeddings。"""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """批量编码文档片段为向量列表。

        Args:
            texts: 待编码文本列表。

        Returns:
            与输入等长的浮点向量列表。
        """
        cleaned = [str(text or "") for text in texts]
        if not cleaned:
            return []
        matrix = encode_passages(cleaned)
        return [row.tolist() for row in matrix]

    def embed_query(self, text: str) -> list[float]:
        """编码单条查询文本为向量。

        Args:
            text: 查询文本。

        Returns:
            一维浮点向量。
        """
        matrix = encode_query(str(text or ""))
        return matrix[0].tolist()


def _select_llm_endpoint(settings: Any) -> tuple[str, str, str]:
    """按项目通道优先级选择可用的 OpenAI-compatible 端点。

    Args:
        settings: 运行配置对象。

    Returns:
        (base_url, api_key, model_id) 三元组。

    Raises:
        RuntimeError: 未配置任何有效模型通道密钥时抛出。
    """
    target = str(getattr(settings, "model", "") or "").strip()
    candidates = (
        (
            str(getattr(settings, "bailian_base_url", "") or ""),
            str(getattr(settings, "bailian_api_key", "") or ""),
            str(getattr(settings, "bailian_model", "") or target),
        ),
        (
            str(getattr(settings, "sensenova_overseas_base_url", "") or ""),
            str(getattr(settings, "sensenova_overseas_api_key", "") or ""),
            str(getattr(settings, "sensenova_overseas_model", "") or target),
        ),
        (
            str(getattr(settings, "dots_base_url", "") or ""),
            str(getattr(settings, "dots_api_key", "") or ""),
            str(getattr(settings, "dots_model", "") or target),
        ),
        (
            str(getattr(settings, "base_url", "") or ""),
            str(getattr(settings, "api_key", "") or ""),
            target,
        ),
        (
            str(getattr(settings, "base_url", "") or ""),
            str(getattr(settings, "sensenova_cn_secondary_api_key", "") or ""),
            target,
        ),
    )
    for base_url, api_key, model_id in candidates:
        if base_url.strip() and api_key.strip() and model_id.strip():
            return base_url.strip().rstrip("/"), api_key.strip(), model_id.strip()
    raise RuntimeError("未配置可用的大模型通道，无法运行 Ragas 生成质量评测")


def build_ragas_llm(settings: Any = None) -> LangchainLLMWrapper:
    """构造供 Ragas 使用的评估 LLM 包装器。

    Args:
        settings: 可选配置对象；缺省时加载当前项目配置。

    Returns:
        Ragas ``LangchainLLMWrapper`` 实例。
    """
    cfg = settings or load_config()
    base_url, api_key, model_id = _select_llm_endpoint(cfg)
    timeout = float(getattr(cfg, "llm_timeout", 60.0) or 60.0)
    chat_model = ChatOpenAI(
        model=model_id,
        api_key=api_key,
        base_url=base_url,
        temperature=0.0,
        timeout=timeout,
        max_retries=2,
    )
    return LangchainLLMWrapper(chat_model)


def build_ragas_embeddings() -> LangchainEmbeddingsWrapper:
    """构造基于本地向量服务的 Ragas Embeddings 包装器。"""
    return LangchainEmbeddingsWrapper(_LocalRagasEmbeddings())


def build_ragas_metrics() -> list[Any]:
    """构造 Ragas 生成层三项标准指标实例。"""
    return [
        ResponseRelevancy(),
        ContextRelevance(),
        Faithfulness(),
    ]


def build_ragas_dataset(samples: Sequence[Mapping[str, Any]]) -> Dataset:
    """按标准四字段构造可供 ``ragas.evaluate`` 消费的数据集。

    Args:
        samples: 样本序列，每条包含 ``question``、``contexts``、``answer``、``ground_truth``。

    Returns:
        HuggingFace ``Dataset`` 对象。
    """
    questions: list[str] = []
    contexts: list[list[str]] = []
    answers: list[str] = []
    ground_truths: list[str] = []
    for sample in samples:
        questions.append(str(sample.get("question") or ""))
        raw_contexts = sample.get("contexts") or []
        ctx_list = [str(item) for item in raw_contexts if str(item or "").strip()]
        contexts.append(ctx_list or [""])
        answers.append(str(sample.get("answer") or ""))
        ground_truths.append(str(sample.get("ground_truth") or ""))
    return Dataset.from_dict(
        {
            "question": questions,
            "contexts": contexts,
            "answer": answers,
            "ground_truth": ground_truths,
        }
    )


def _clean_score(value: Any) -> float | None:
    """将 Ragas 返回分值归一为有限浮点数；NaN/非法值返回 None。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    num = float(value)
    if not math.isfinite(num):
        return None
    return num


def _extract_rows(result: Any) -> list[dict[str, float | None]]:
    """从 Ragas ``evaluate`` 返回对象中提取逐例归一化分值。

    Args:
        result: ``ragas.evaluate`` 的返回值（EvaluationResult、DataFrame 或字典列表）。

    Returns:
        与输入样本等长的逐例字典列表，键固定为 ``RAGAS_METRIC_KEYS``。
    """
    raw_rows: Sequence[Mapping[str, Any]]
    if hasattr(result, "scores") and isinstance(result.scores, Sequence):
        raw_rows = result.scores
    elif hasattr(result, "to_pandas"):
        raw_rows = result.to_pandas().to_dict(orient="records")
    elif isinstance(result, Sequence):
        raw_rows = result
    else:
        raw_rows = []

    parsed: list[dict[str, float | None]] = []
    for row in raw_rows:
        item: dict[str, float | None] = {key: None for key in RAGAS_METRIC_KEYS}
        if isinstance(row, Mapping):
            for col, raw_val in row.items():
                canonical = _COLUMN_ALIASES.get(str(col))
                if canonical is None:
                    continue
                cleaned = _clean_score(raw_val)
                if cleaned is not None:
                    item[canonical] = round(cleaned, 4)
        parsed.append(item)
    return parsed


def evaluate_with_ragas(
    samples: Sequence[Mapping[str, Any]],
    *,
    evaluate_fn: Callable[..., Any] | None = None,
    llm: Any = None,
    embeddings: Any = None,
    metrics_list: Sequence[Any] | None = None,
) -> dict[str, Any]:
    """调用 Ragas 框架对生成样本评估三项核心指标并做 Bootstrap 汇总。

    Args:
        samples: 样本列表，每条含 ``question``、``contexts``、``answer``、``ground_truth``。
        evaluate_fn: 可选的评估函数替身（测试注入用，默认为 ``ragas.evaluate``）。
        llm: 可选 Ragas LLM 包装器（缺省时按当前配置自动构造）。
        embeddings: 可选 Ragas Embeddings 包装器（缺省时复用本地向量服务）。
        metrics_list: 可选指标实例列表（缺省为 ResponseRelevancy/ContextRelevance/Faithfulness）。

    Returns:
        含 ``n``、``per_case`` 与 ``summary``（每项均带 mean 与 95% CI）的字典。
    """
    if not samples:
        return {
            "n": 0,
            "per_case": [],
            "summary": {key: metrics.summarize([]) for key in RAGAS_METRIC_KEYS},
        }
    dataset = build_ragas_dataset(samples)
    chosen_metrics = list(metrics_list) if metrics_list is not None else build_ragas_metrics()
    eval_fn = evaluate_fn or ragas_evaluate
    if evaluate_fn is None:
        eval_llm = llm or build_ragas_llm()
        eval_emb = embeddings or build_ragas_embeddings()
        raw_result = eval_fn(
            dataset=dataset,
            metrics=chosen_metrics,
            llm=eval_llm,
            embeddings=eval_emb,
            show_progress=False,
        )
    else:
        raw_result = eval_fn(
            dataset=dataset,
            metrics=chosen_metrics,
            llm=llm,
            embeddings=embeddings,
        )

    per_case = _extract_rows(raw_result)
    while len(per_case) < len(samples):
        per_case.append({key: None for key in RAGAS_METRIC_KEYS})
    per_case = per_case[:len(samples)]

    summary: dict[str, dict[str, Any]] = {}
    for key in RAGAS_METRIC_KEYS:
        vals = [row[key] for row in per_case if row.get(key) is not None]
        summary[key] = metrics.summarize(vals)

    return {
        "n": len(samples),
        "per_case": per_case,
        "summary": summary,
    }


__all__ = [
    "RAGAS_METRIC_KEYS",
    "build_ragas_dataset",
    "build_ragas_embeddings",
    "build_ragas_llm",
    "build_ragas_metrics",
    "evaluate_with_ragas",
]
