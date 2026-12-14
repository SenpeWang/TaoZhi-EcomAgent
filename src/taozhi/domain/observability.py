"""轻量指标采集（PRD N3）：Agent 成功率 / RAG 命中率 / LLM 成本 / 耗时。"""

from __future__ import annotations

import math
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

_lock = threading.RLock()
_counters: dict[str, float] = {}
_timers: dict[str, list[float]] = {}

_DEFAULT_PRICES = {"fast": 0.0004, "strong": 0.006, "vision": 0.003}
_PRICE_PER_1K: dict[str, float] = dict(_DEFAULT_PRICES)


def configure_pricing(prices: Mapping[str, float]) -> None:
    """由运行时配置层注入各模型层级的 1K Token 美元单价。"""
    with _lock:
        for tier, raw in prices.items():
            try:
                val = float(raw)
            except (TypeError, ValueError):
                continue
            if math.isfinite(val) and val >= 0.0:
                _PRICE_PER_1K[str(tier).lower()] = val


def price_per_1k(tier: str) -> float:
    """获取指定 tier 的每 1K Token 单价（美元）。"""
    key = str(getattr(tier, "value", tier) or "").strip().lower()
    with _lock:
        return _PRICE_PER_1K.get(key, 0.0)


def estimate_cost_usd(tier: str, prompt_tokens: int, completion_tokens: int) -> float:
    """统一口径的模型用量美元估算（evals 与 observability 共用唯一实现）。"""
    tot = max(0, int(prompt_tokens or 0)) + max(0, int(completion_tokens or 0))
    return tot / 1000.0 * price_per_1k(tier)


@dataclass
class UsageAccumulator:
    """线程/协程作用域内的单次业务请求 LLM 用量与容错事件累计器。"""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    llm_attempts: int = 0
    llm_errors: int = 0
    failovers: int = 0
    json_parse_attempts: int = 0
    json_retries: int = 0
    _lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, repr=False, compare=False
    )

    def add_call(
        self,
        tier: str,
        prompt_tokens: int,
        completion_tokens: int,
        *,
        failover: bool = False,
    ) -> None:
        """累计单次大模型调用的 Token 消耗、估算成本与故障转移次数。"""
        pt = max(0, int(prompt_tokens or 0))
        ct = max(0, int(completion_tokens or 0))
        tot = pt + ct
        cost = estimate_cost_usd(tier, pt, ct)
        with self._lock:
            self.prompt_tokens += pt
            self.completion_tokens += ct
            self.total_tokens += tot
            self.cost_usd += cost
            self.llm_attempts += 1
            if failover:
                self.failovers += 1

    def add_error(self) -> None:
        """累计一次大模型调用失败计数。"""
        with self._lock:
            self.llm_attempts += 1
            self.llm_errors += 1

    def add_json_attempt(self, *, is_retry: bool = False) -> None:
        """累计结构化 JSON 解析尝试及重试次数。"""
        with self._lock:
            self.json_parse_attempts += 1
            if is_retry:
                self.json_retries += 1

    def to_dict(self) -> dict[str, Any]:
        """导出可序列化的 Token 与重试统计字典。"""
        with self._lock:
            return {
                "prompt_tokens": int(self.prompt_tokens),
                "completion_tokens": int(self.completion_tokens),
                "total_tokens": int(self.total_tokens),
                "cost_usd": round(float(self.cost_usd), 6),
                "llm_attempts": int(self.llm_attempts),
                "llm_errors": int(self.llm_errors),
                "failovers": int(self.failovers),
                "json_parse_attempts": int(self.json_parse_attempts),
                "json_retries": int(self.json_retries),
            }


_ACTIVE_USAGE: ContextVar[UsageAccumulator | None] = ContextVar("taozhi_active_usage", default=None)


@contextmanager
def usage_scope() -> Iterator[UsageAccumulator]:
    """在当前任务/线程上下文挂载独立用量累计器，隔离并发智能体统计。"""
    acc = UsageAccumulator()
    tok = _ACTIVE_USAGE.set(acc)
    try:
        yield acc
    finally:
        _ACTIVE_USAGE.reset(tok)


def get_active_usage() -> UsageAccumulator | None:
    """返回当前上下文激活的用量累计器（未挂载时为 None）。"""
    return _ACTIVE_USAGE.get()


def inc(name: str, value: float = 1.0) -> None:
    """按指标名线程安全递增计数器。"""
    with _lock:
        _counters[name] = _counters.get(name, 0.0) + value


def observe(name: str, seconds: float) -> None:
    """记录耗时观测样本（保留最近 2000 条）。"""
    val = float(seconds)
    if not math.isfinite(val) or val < 0.0:
        val = 0.0
    with _lock:
        values = _timers.setdefault(name, [])
        values.append(val)
        if len(values) > 2000:
            del values[:-2000]


def record_llm_call(
    tier: str,
    seconds: float,
    prompt_tokens: int,
    completion_tokens: int,
    *,
    failover: bool = False,
) -> None:
    """原子记录一次大模型调用的延迟、Token 消耗与容灾切换指标。"""
    tier_key = str(getattr(tier, "value", tier) or "fast").strip().lower()
    pt = max(0, int(prompt_tokens or 0))
    ct = max(0, int(completion_tokens or 0))
    sec = (
        float(seconds)
        if math.isfinite(float(seconds or 0.0)) and float(seconds or 0.0) >= 0.0
        else 0.0
    )
    with _lock:
        _counters[f"llm.calls.{tier_key}"] = _counters.get(f"llm.calls.{tier_key}", 0.0) + 1.0
        _counters["llm.calls.total"] = _counters.get("llm.calls.total", 0.0) + 1.0
        _counters[f"llm.tokens.prompt.{tier_key}"] = (
            _counters.get(f"llm.tokens.prompt.{tier_key}", 0.0) + pt
        )
        _counters[f"llm.tokens.completion.{tier_key}"] = (
            _counters.get(f"llm.tokens.completion.{tier_key}", 0.0) + ct
        )
        if failover:
            _counters["llm.failovers.total"] = _counters.get("llm.failovers.total", 0.0) + 1.0
        values = _timers.setdefault(f"llm.latency.{tier_key}", [])
        values.append(sec)
        if len(values) > 2000:
            del values[:-2000]
    acc = _ACTIVE_USAGE.get()
    if acc is not None:
        acc.add_call(tier_key, pt, ct, failover=failover)


def record_llm_error(tier: str) -> None:
    """记录一次大模型调用异常计数。"""
    tier_key = str(getattr(tier, "value", tier) or "fast").strip().lower()
    with _lock:
        _counters[f"llm.errors.{tier_key}"] = _counters.get(f"llm.errors.{tier_key}", 0.0) + 1.0
        _counters["llm.errors.total"] = _counters.get("llm.errors.total", 0.0) + 1.0
    acc = _ACTIVE_USAGE.get()
    if acc is not None:
        acc.add_error()


def percentile(name: str, p: float = 0.95) -> float:
    """计算指定耗时指标的分位数（默认 P95，p 自动钳位至 [0.0, 1.0]）。"""
    clamped = max(0.0, min(1.0, float(p)))
    with _lock:
        values = sorted(_timers.get(name, []))
    if not values:
        return 0.0
    idx = min(len(values) - 1, max(0, int(round((len(values) - 1) * clamped))))
    return values[idx]


def record_retrieval(count: int) -> None:
    """按实际完成的知识检索记录调用次数及命中次数。"""
    with _lock:
        _counters["rag.calls.total"] = _counters.get("rag.calls.total", 0) + 1
        if count:
            _counters["rag.hits.total"] = _counters.get("rag.hits.total", 0) + 1


def snapshot() -> dict[str, float]:
    """按已结束的模型调用和实际完成的检索计算错误率与命中率。"""
    with _lock:
        out = dict(_counters)
    errors = out.get("llm.errors.total", 0.0)
    completed = out.get("llm.calls.total", 0.0) + errors
    out["llm.error_rate"] = errors / completed if completed else 0.0
    calls = out.get("rag.calls.total", 0.0)
    out["rag.hit_rate"] = out.get("rag.hits.total", 0.0) / calls if calls else 0.0
    return out


def token_usage() -> dict[str, float]:
    """累计 Token 用量与估算成本（美元），口径与 _PRICE_PER_1K 同源。"""
    with _lock:
        counters = dict(_counters)
        tiers = list(_PRICE_PER_1K)
    prompt = comp = cost = 0.0
    for tier in tiers:
        p_tok = counters.get(f"llm.tokens.prompt.{tier}", 0.0)
        c_tok = counters.get(f"llm.tokens.completion.{tier}", 0.0)
        prompt += p_tok
        comp += c_tok
        cost += estimate_cost_usd(tier, int(p_tok), int(c_tok))
    return {
        "prompt_tokens": prompt,
        "completion_tokens": comp,
        "total_tokens": prompt + comp,
        "cost_usd": cost,
    }


def reset() -> None:
    """清空进程级计数器与耗时样本（仅供测试隔离使用）。"""
    with _lock:
        _counters.clear()
        _timers.clear()
        _PRICE_PER_1K.clear()
        _PRICE_PER_1K.update(_DEFAULT_PRICES)
