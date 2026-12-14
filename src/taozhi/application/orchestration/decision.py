"""编排层离散决策与意图路由引擎。

为智能体任务编排与多专家路由提供高确定性、低延迟、强类型的 Choice 离散类别选择原语
（基于本地向量余弦近邻、规则兜底或模型约束裁决）。
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict
from enum import Enum

import numpy as np
from pydantic import BaseModel, Field

from taozhi.domain.ai.json_parse import parse_model_json
from taozhi.domain.interfaces.rag import get_rag_ports

logger = logging.getLogger("taozhi.application.orchestration.decision")


class DecisionPath(str, Enum):
    """决策执行路径。"""

    FAST_SEMANTIC = "fast_semantic"
    FAST_LLM = "fast_llm"
    HEURISTIC_FALLBACK = "heuristic_fallback"


class ChoiceResult(BaseModel):
    """Choice 原语决策结果。"""

    selected: list[str] = Field(description="选中的选项 key 列表")
    confidence: float = Field(ge=0.0, le=1.0, description="决策综合置信度")
    distribution: dict[str, float] = Field(default_factory=dict, description="所有候选项的概率分布")
    rationale: str = Field(description="决策理由或推导依据")
    path: DecisionPath = Field(description="实际执行路径")
    latency_ms: float = Field(description="决策耗时（毫秒）")


class DecisionEngine:
    """离散决策与意图路由引擎。

    提供线程安全的高性能离散决策原语调用与语义向量缓存。
    """

    _MAX_VECTOR_CACHE = 256

    def __init__(
        self,
        semantic_threshold: float = 0.40,
        margin_threshold: float = 0.12,
        temperature: float = 0.06,
    ) -> None:
        """初始化决策引擎。

        Args:
            semantic_threshold: 快速语义路径采纳的最小 Top-1 概率阈值。
            margin_threshold: Top-1 与 Top-2 的最小显著性差值阈值。
            temperature: 语义相似度 Softmax 温度系数。
        """
        self.semantic_threshold = semantic_threshold
        self.margin_threshold = margin_threshold
        self.temperature = temperature
        self._vector_cache: OrderedDict[str, tuple[list[str], np.ndarray]] = OrderedDict()
        self._cache_lock = threading.Lock()

    def _hash_options(self, options: dict[str, str]) -> str:
        """计算选项集合的唯一哈希指纹。"""
        serialized = json.dumps(sorted(options.items()), ensure_ascii=False)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def _get_option_vectors(self, options: dict[str, str]) -> tuple[list[str], np.ndarray]:
        """获取并有界 LRU 缓存候选项的语义向量矩阵。

        Args:
            options: 候选项字典 {key: description}。

        Returns:
            元组 (keys, vectors_matrix)，其中 vectors_matrix 形状为 (N, Dim)。
        """
        opt_hash = self._hash_options(options)
        with self._cache_lock:
            if opt_hash in self._vector_cache:
                self._vector_cache.move_to_end(opt_hash)
                return self._vector_cache[opt_hash]

        keys = list(options.keys())
        descriptions = [f"{k}：{options[k]}" for k in keys]
        vectors = np.asarray(
            get_rag_ports().embeddings.encode_passages(descriptions), dtype=np.float32
        )

        with self._cache_lock:
            self._vector_cache[opt_hash] = (keys, vectors)
            self._vector_cache.move_to_end(opt_hash)
            while len(self._vector_cache) > self._MAX_VECTOR_CACHE:
                self._vector_cache.popitem(last=False)
        return keys, vectors

    def choice(
        self,
        context: str,
        options: dict[str, str],
        multi_select: bool = False,
        top_k: int = 1,
        force_llm: bool = False,
        allow_llm: bool = True,
    ) -> ChoiceResult:
        """执行离散选择决策（Choice 原语）。

        根据上下文 context 从 options 候选集中挑选最适合的目标选项。

        Args:
            context: 决策上下文或用户问题。
            options: 候选项字典，格式为 {option_key: description}。
            multi_select: 是否允许多选。
            top_k: 最多选择的选项个数。
            force_llm: 是否强制跳过语义快道直接调用 LLM。
            allow_llm: 是否允许调用外部大模型（若为 False 则保证零外部网络/大模型调用）。

        Returns:
            ChoiceResult: 结构化决策结果，包含选择项、置信度、概率分布及耗时。
        """
        start_time = time.monotonic()
        effective_k = 1 if not multi_select else max(1, int(top_k))
        if not options:
            elapsed = (time.monotonic() - start_time) * 1000
            return ChoiceResult(
                selected=[],
                confidence=0.0,
                distribution={},
                rationale="选项集合为空",
                path=DecisionPath.HEURISTIC_FALLBACK,
                latency_ms=elapsed,
            )

        if not force_llm and get_rag_ports().embeddings.available():
            try:
                keys, opt_vecs = self._get_option_vectors(options)
                q_vec = get_rag_ports().embeddings.encode_query(context)
                sims = np.dot(opt_vecs, q_vec)

                shifted_sims = (sims - np.max(sims)) / self.temperature
                exp_sims = np.exp(shifted_sims)
                probs = exp_sims / np.sum(exp_sims)

                sorted_indices = np.argsort(-probs)
                top_idx = sorted_indices[0]
                second_idx = sorted_indices[1] if len(sorted_indices) > 1 else top_idx

                top_prob = float(probs[top_idx])
                margin = top_prob - float(probs[second_idx]) if len(sorted_indices) > 1 else 1.0

                dist = {keys[i]: round(float(probs[i]), 4) for i in sorted_indices}

                if multi_select and not allow_llm:
                    selected_keys = [keys[i] for i in sorted_indices[:effective_k]]
                    elapsed = (time.monotonic() - start_time) * 1000
                    return ChoiceResult(
                        selected=selected_keys,
                        confidence=round(top_prob, 4),
                        distribution=dist,
                        rationale=f"语义向量多选近邻，Top-1 置信度 {top_prob:.1%}",
                        path=DecisionPath.FAST_SEMANTIC,
                        latency_ms=round(elapsed, 2),
                    )

                if (
                    not multi_select
                    and top_prob >= self.semantic_threshold
                    and margin >= self.margin_threshold
                ):
                    elapsed = (time.monotonic() - start_time) * 1000
                    return ChoiceResult(
                        selected=[keys[top_idx]],
                        confidence=round(top_prob, 4),
                        distribution=dist,
                        rationale=f"语义向量近邻直选，置信度 {top_prob:.1%}，优势差 {margin:.1%}",
                        path=DecisionPath.FAST_SEMANTIC,
                        latency_ms=round(elapsed, 2),
                    )
            except Exception as e:
                logger.warning("语义向量快道匹配异常: %s", e)

        if not allow_llm:
            return self._heuristic_choice(context, options, multi_select, effective_k, start_time)

        return self._llm_choice(context, options, multi_select, effective_k, start_time)

    def _heuristic_choice(
        self,
        context: str,
        options: dict[str, str],
        multi_select: bool,
        top_k: int,
        start_time: float,
    ) -> ChoiceResult:
        """纯本地启发式规则匹配，绝对不发起任何外部网络/LLM 请求。"""
        from taozhi.domain.ranking import tokenize_zh

        matched = []
        context_tokens = set(tokenize_zh(context))
        for k, desc in options.items():
            words = [k] + [w for w in tokenize_zh(desc) if len(w) >= 2]
            if k in context or any(
                w in context_tokens or (len(w) >= 2 and w in context) for w in words
            ):
                matched.append(k)
        if not matched:
            matched = [list(options.keys())[0]]
        selected = matched[:top_k] if multi_select else [matched[0]]
        elapsed = (time.monotonic() - start_time) * 1000
        dist = {k: 1.0 / len(selected) for k in selected}
        return ChoiceResult(
            selected=selected,
            confidence=0.6,
            distribution=dist,
            rationale="本地启发式规则匹配兜底（零模型外部调用）",
            path=DecisionPath.HEURISTIC_FALLBACK,
            latency_ms=round(elapsed, 2),
        )

    def _llm_choice(
        self,
        context: str,
        options: dict[str, str],
        multi_select: bool,
        top_k: int,
        start_time: float,
    ) -> ChoiceResult:
        """调用结构化 Fast LLM 进行约束型离散决策。"""
        from taozhi.domain.observability import usage_scope

        from .prompts import ORCHESTRATION_PROMPTS

        options_desc = "\n".join([f"- {k}: {v}" for k, v in options.items()])
        effective_k = 1 if not multi_select else max(1, int(top_k))
        select_mode = (
            f"选择 1 到 {effective_k} 个最匹配的选项" if multi_select else "选择 1 个最匹配的选项"
        )

        system_prompt, user_prompt = ORCHESTRATION_PROMPTS.render(
            "orchestration.choice",
            {"options_desc": options_desc, "select_mode": select_mode, "context": context},
        )
        try:
            with usage_scope() as llm_usage:
                raw = get_rag_ports().model.chat(
                    [{"role": "user", "content": user_prompt or ""}],
                    system=system_prompt or "",
                    tier="fast",
                    max_tokens=250,
                )
                llm_usage.add_json_attempt()
                try:
                    parsed = parse_model_json(raw, None)
                    data = parsed if isinstance(parsed, dict) else None
                except Exception:
                    data = None
                if data is None:
                    logger.warning("结构化决策输出解析失败，回退关键词候选")
            if isinstance(data, dict):
                candidates = data.get("selected", [])
                if isinstance(candidates, str):
                    candidates = [candidates]
                valid = [c for c in candidates if c in options][:effective_k]
                if not valid:
                    valid = [list(options.keys())[0]]

                conf = float(data.get("confidence", 0.85))
                conf = max(0.0, min(1.0, conf))
                dist = data.get("distribution", {})
                if not isinstance(dist, dict):
                    dist = {c: 1.0 / len(valid) for c in valid}

                elapsed = (time.monotonic() - start_time) * 1000
                return ChoiceResult(
                    selected=valid,
                    confidence=round(conf, 4),
                    distribution=dist,
                    rationale=str(data.get("rationale", "LLM 结构化决策裁决")),
                    path=DecisionPath.FAST_LLM,
                    latency_ms=round(elapsed, 2),
                )
        except Exception as e:
            logger.error("决策引擎 LLM 调用失败: %s", e)

        elapsed = (time.monotonic() - start_time) * 1000
        fallback_key = list(options.keys())[0]
        return ChoiceResult(
            selected=[fallback_key],
            confidence=0.5,
            distribution={fallback_key: 1.0},
            rationale="系统降级采用首选默认项",
            path=DecisionPath.HEURISTIC_FALLBACK,
            latency_ms=round(elapsed, 2),
        )


_global_decision_engine: DecisionEngine | None = None
_engine_lock = threading.Lock()


def get_decision_engine() -> DecisionEngine:
    """获取决策引擎的全局单例实例。"""
    global _global_decision_engine
    if _global_decision_engine is None:
        with _engine_lock:
            if _global_decision_engine is None:
                _global_decision_engine = DecisionEngine()
    return _global_decision_engine
