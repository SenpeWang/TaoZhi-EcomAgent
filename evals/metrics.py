"""检索排名、答案引用和配对自举的指标实现，口径见 BENCHMARK.md。"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any

import numpy as np

DEFAULT_BOOTSTRAP = 1000
DEFAULT_SEED = 20261016


def precision_at_k(ranked: Sequence[str], relevant: Iterable[str], k: int) -> float:
    """前 k 个槽位中的相关项占比（固定以 k 为分母，避免返回条数不足时虚高）。"""
    if k <= 0:
        return 0.0
    exp = set(relevant)
    top = ranked[:k]
    if not top:
        return 0.0
    return sum(1 for t in top if t in exp) / k


def recall_at_k(ranked: Sequence[str], relevant: Iterable[str], k: int) -> float:
    """前 k 条覆盖了全部相关项的比例。"""
    exp = set(relevant)
    if not exp:
        return 0.0
    got = {t for t in ranked[:k] if t in exp}
    return len(got) / len(exp)


def reciprocal_rank(ranked: Sequence[str], relevant: Iterable[str]) -> float:
    """第一条相关项的倒数排名；无命中返回 0。"""
    exp = set(relevant)
    for i, t in enumerate(ranked):
        if t in exp:
            return 1.0 / (i + 1)
    return 0.0


def ndcg_at_k(ranked: Sequence[str], relevant: Iterable[str], k: int) -> float:
    """二值相关性的 nDCG@k：排序越靠前越好，同时惩罚相关项被埋没。"""
    exp = set(relevant)
    if not exp:
        return 0.0
    dcg = sum(1.0 / np.log2(i + 2) for i, t in enumerate(ranked[:k]) if t in exp)
    ideal = sum(1.0 / np.log2(i + 2) for i in range(min(len(exp), k)))
    return float(dcg / ideal) if ideal > 0 else 0.0


def pass_at_k(success_counts: Sequence[int], trial_counts: Sequence[int], k: int) -> float | None:
    """pass@k 的无偏估计：每个任务 k 次尝试中至少一次成功的平均概率。

    Args:
        success_counts: 每个任务的成功 trial 数。
        trial_counts: 每个任务的 trial 总数。
        k: 采样次数；必须不大于每个任务的最小 trial 数。

    Returns:
        平均 pass@k；无法估计时返回 None。
    """
    from math import comb

    if not success_counts or k < 1:
        return None
    if any(n < k for n in trial_counts):
        return None
    values = []
    for successes, trials in zip(success_counts, trial_counts):
        total = comb(trials, k)
        values.append(
            1.0 - (comb(trials - successes, k) / total if trials - successes >= k else 0.0)
        )
    return float(sum(values) / len(values))


def pass_pow_k_estimate(
    success_counts: Sequence[int], trial_counts: Sequence[int], k: int
) -> float | None:
    """pass^k 的无偏估计：每个任务 k 次尝试全部成功的平均概率。"""
    from math import comb

    if not success_counts or k < 1:
        return None
    if any(n < k for n in trial_counts):
        return None
    values = [
        comb(successes, k) / comb(trials, k)
        for successes, trials in zip(success_counts, trial_counts)
    ]
    return float(sum(values) / len(values))


def wilson_interval(successes: int, total: int, z: float = 1.96) -> tuple[float, float] | None:
    """二项比例的 Wilson 95% 置信区间；样本为空时返回 None。"""
    if total <= 0:
        return None
    p = successes / total
    denom = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    half = z * ((p * (1 - p) / total + z * z / (4 * total * total)) ** 0.5) / denom
    return (max(0.0, round(centre - half, 4)), min(1.0, round(centre + half, 4)))


def pass_pow_k(runs: Sequence[bool]) -> float:
    """pass^k：同一用例跑 k 次是否全部通过（非确定性系统必须看这个）。

    输入是 k 次独立运行的结果，返回 1.0 表示 k 次全过；任何一次失败即为 0.0。
    单次通过率（mean）会系统性高估稳定性，两个数要一起报。
    """
    return 1.0 if runs and all(runs) else 0.0


def summarize(
    values: Sequence[float], bootstrap: int = DEFAULT_BOOTSTRAP, seed: int = DEFAULT_SEED
) -> dict:
    """点估计 + 自举置信区间。样本为空时返回 n=0，不编造数字。

    保留完整精度，取整交给渲染层——在计算层取整会让基线对比出现假的"无变化"。
    """
    arr = np.asarray(list(values), dtype="float64")
    n = int(arr.size)
    if n == 0:
        return {"n": 0, "mean": None, "ci95_low": None, "ci95_high": None}
    mean = float(arr.mean())
    if n == 1 or bootstrap <= 0:
        return {"n": n, "mean": mean, "ci95_low": None, "ci95_high": None}
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, n, size=(bootstrap, n))
    means = arr[idx].mean(axis=1)
    return {
        "n": n,
        "mean": mean,
        "ci95_low": float(np.percentile(means, 2.5)),
        "ci95_high": float(np.percentile(means, 97.5)),
    }


def retrieval_report(
    cases: Sequence[dict],
    max_k: int = 8,
    ks: Sequence[int] = (1, 3, 8),
    bootstrap: int = DEFAULT_BOOTSTRAP,
) -> dict:
    """给定 [(ranked_titles, expected_titles)] 计算整套检索指标。

    返回每个 k 的 precision / recall / ndcg，外加 MRR 与各自置信区间。
    """
    out: dict = {"n": len(cases), "ks": list(ks), "per_k": {}}
    if not cases:
        return out
    for k in ks:
        if k > max_k:
            continue
        out["per_k"][f"precision@{k}"] = summarize(
            [precision_at_k(r, e, k) for r, e in cases], bootstrap
        )
        out["per_k"][f"recall@{k}"] = summarize([recall_at_k(r, e, k) for r, e in cases], bootstrap)
        out["per_k"][f"ndcg@{k}"] = summarize([ndcg_at_k(r, e, k) for r, e in cases], bootstrap)
    out["mrr"] = summarize([reciprocal_rank(r, e) for r, e in cases], bootstrap)
    return out


def flat_means(report: dict) -> dict:
    """把 retrieval_report 压平成 {指标名: 均值}，供基线对比使用。"""
    flat = {}
    for name, stat in (report.get("per_k") or {}).items():
        flat[name] = stat["mean"]
    if report.get("mrr"):
        flat["mrr"] = report["mrr"]["mean"]
    return {k: v for k, v in flat.items() if v is not None}


def cost_report(before: dict, after: dict, n: int = 0) -> dict:
    """两次 token_usage() 快照之差 → 本次评估的 token 消耗与估算成本。

    差值取 max(0, …) 防御计数器被 reset 的情况；n>0 才给单题均值（否则不编造）。
    """
    d_prompt = max(
        0.0, float(after.get("prompt_tokens", 0.0)) - float(before.get("prompt_tokens", 0.0))
    )
    d_comp = max(
        0.0,
        float(after.get("completion_tokens", 0.0)) - float(before.get("completion_tokens", 0.0)),
    )
    d_cost = max(0.0, float(after.get("cost_usd", 0.0)) - float(before.get("cost_usd", 0.0)))
    total = d_prompt + d_comp
    out = {
        "prompt_tokens": int(d_prompt),
        "completion_tokens": int(d_comp),
        "total_tokens": int(total),
        "cost_usd": round(d_cost, 6),
    }
    if n > 0:
        out["tokens_per_case"] = round(total / n, 1)
        out["cost_usd_per_case"] = round(d_cost / n, 6)
    return out


def latency_report(seconds: Sequence[float]) -> dict:
    """延迟分布：p50 / p95 / p99 / max / 均值（秒）。空样本不编造。"""
    arr = np.asarray([float(x) for x in seconds], dtype="float64")
    if arr.size == 0:
        return {"n": 0, "p50_s": None, "p95_s": None, "p99_s": None, "max_s": None, "mean_s": None}
    return {
        "n": int(arr.size),
        "p50_s": float(np.percentile(arr, 50)),
        "p95_s": float(np.percentile(arr, 95)),
        "p99_s": float(np.percentile(arr, 99)),
        "max_s": float(arr.max()),
        "mean_s": float(arr.mean()),
    }


_CITE_REF_RE = re.compile(r"\[(\d+)\]")


def cited_document_ids(answer: str, citations: Sequence[dict[str, Any]]) -> set[str]:
    """读取答案中有效引用标号所指的文档。"""
    indices = (int(value) for value in _CITE_REF_RE.findall(answer or ""))
    return {
        citations[index - 1]["document_id"]
        for index in indices
        if 1 <= index <= len(citations) and citations[index - 1].get("document_id")
    }


def citation_accuracy(
    answer: str,
    citations: Sequence[dict[str, Any]],
    expected_docs: Iterable[str] | None = None,
) -> dict:
    """回答内 [i] 引用标号的越界校验与预期出处对齐率。"""
    refs = [int(x) for x in _CITE_REF_RE.findall(answer or "")]
    n_cites = len(citations or [])
    exp = set(expected_docs or [])
    if not refs:
        return {
            "total_refs": 0,
            "valid_refs": 0,
            "in_bounds_rate": None,
            "expected_doc_rate": None,
        }
    valid = [idx for idx in refs if 1 <= idx <= n_cites]
    exp_hits = (
        sum(1 for idx in valid if (citations[idx - 1].get("document_id") in exp)) if exp else None
    )
    return {
        "total_refs": len(refs),
        "valid_refs": len(valid),
        "in_bounds_rate": len(valid) / len(refs),
        "expected_doc_rate": (exp_hits / len(refs)) if (exp and exp_hits is not None) else None,
    }


def sut_token_report(records: Sequence[dict[str, Any]]) -> dict:
    """汇总业务端（SUT）真实 Token 消耗、调用放大倍率、重试与故障转移统计。"""
    n = len(records)
    if not n:
        return {
            "n": 0,
            "cache_hits": 0,
            "cache_hit_rate": None,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cost_usd": 0.0,
            "tokens_per_case": None,
            "tokens_per_uncached_case": None,
            "estimated_cache_tokens_saved": 0,
            "token_p50": None,
            "token_p95": None,
            "total_llm_attempts": 0,
            "avg_attempts_per_uncached_case": None,
            "json_retry_rate": None,
            "failover_rate": None,
            "llm_error_rate": None,
            "by_role": {},
        }
    p_tok = sum(int(r.get("prompt_tokens") or 0) for r in records)
    c_tok = sum(int(r.get("completion_tokens") or 0) for r in records)
    tot_tok = p_tok + c_tok
    cost = sum(float(r.get("cost_usd") or 0.0) for r in records)
    cache_hits = sum(1 for r in records if r.get("cache_hit"))
    uncached = [r for r in records if not r.get("cache_hit")]
    uncached_n = len(uncached)
    uncached_tok = sum(int(r.get("total_tokens") or 0) for r in uncached)
    avg_uncached = (uncached_tok / uncached_n) if uncached_n else None
    saved = (
        int(round(cache_hits * avg_uncached)) if (cache_hits and avg_uncached is not None) else 0
    )
    per_case_tok = np.asarray([int(r.get("total_tokens") or 0) for r in records], dtype="float64")
    attempts = sum(int(r.get("llm_attempts") or 0) for r in records)
    errors = sum(int(r.get("llm_errors") or 0) for r in records)
    with_json_retry = sum(1 for r in uncached if int(r.get("json_retries") or 0) > 0)
    with_failover = sum(1 for r in uncached if int(r.get("failovers") or 0) > 0)
    by_role: dict[str, dict[str, Any]] = {}
    for r in records:
        for role, rv in (r.get("by_role") or {}).items():
            b = by_role.setdefault(
                role,
                {
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "cost_usd": 0.0,
                    "llm_attempts": 0,
                },
            )
            b["prompt_tokens"] += int(rv.get("prompt_tokens") or 0)
            b["completion_tokens"] += int(rv.get("completion_tokens") or 0)
            b["total_tokens"] += int(rv.get("total_tokens") or 0)
            b["cost_usd"] = round(b["cost_usd"] + float(rv.get("cost_usd") or 0.0), 6)
            b["llm_attempts"] += int(rv.get("llm_attempts") or 0)
    return {
        "n": n,
        "cache_hits": cache_hits,
        "cache_hit_rate": round(cache_hits / n, 4),
        "prompt_tokens": p_tok,
        "completion_tokens": c_tok,
        "total_tokens": tot_tok,
        "cost_usd": round(cost, 6),
        "tokens_per_case": round(tot_tok / n, 1),
        "tokens_per_uncached_case": round(avg_uncached, 1) if avg_uncached is not None else None,
        "estimated_cache_tokens_saved": saved,
        "token_p50": int(round(float(np.percentile(per_case_tok, 50)))),
        "token_p95": int(round(float(np.percentile(per_case_tok, 95)))),
        "total_llm_attempts": attempts,
        "avg_attempts_per_uncached_case": round(attempts / uncached_n, 2) if uncached_n else None,
        "json_retry_rate": round(with_json_retry / uncached_n, 4) if uncached_n else None,
        "failover_rate": round(with_failover / uncached_n, 4) if uncached_n else None,
        "llm_error_rate": round(errors / attempts, 4) if attempts else 0.0,
        "by_role": by_role,
    }


def latency_slo_report(
    e2e_seconds: Sequence[float],
    stage_records: Sequence[dict[str, Any]] | None = None,
    sla_pairs: Sequence[tuple] | None = None,
    degraded_records: Sequence[dict[str, Any]] | None = None,
) -> dict:
    """端到端延迟分布 + 分阶段耗时 p50/p95（ms）+ SLA 超标率 + 基础设施降级率。"""
    base = latency_report(e2e_seconds)
    stage_buckets: dict[str, list] = {}
    for sr in stage_records or []:
        for k, v in (sr or {}).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool) and k.endswith("_ms"):
                stage_buckets.setdefault(k, []).append(float(v))
    stage_p50_ms: dict[str, int] = {}
    stage_p95_ms: dict[str, int] = {}
    for k, vals in sorted(stage_buckets.items()):
        arr = np.asarray(vals, dtype="float64")
        stage_p50_ms[k] = int(round(float(np.percentile(arr, 50))))
        stage_p95_ms[k] = int(round(float(np.percentile(arr, 95))))

    breach_count = 0
    if sla_pairs:
        breach_count = sum(
            1
            for actual, limit in sla_pairs
            if actual is not None and limit is not None and actual > limit
        )
    sla_n = len(sla_pairs or [])

    degraded_rates: dict[str, float] = {}
    if degraded_records:
        dn = len(degraded_records)
        for flag in (
            "es_fallback",
            "rerank_fallback",
            "ann_blocked",
            "hyde_used",
            "adaptive_retry",
            "json_retry_used",
            "llm_failover_used",
            "specialist_failed",
        ):
            cnt = sum(1 for d in degraded_records if d and d.get(flag))
            degraded_rates[f"{flag}_rate"] = round(cnt / dn, 4)

    base.update(
        {
            "stage_p50_ms": stage_p50_ms,
            "stage_p95_ms": stage_p95_ms,
            "sla_n": sla_n,
            "sla_breach_count": breach_count,
            "sla_breach_rate": round(breach_count / sla_n, 4) if sla_n else None,
            "degraded_rates": degraded_rates,
        }
    )
    return base


def throughput_report(
    wall_seconds: float,
    n: int,
    concurrency: int,
    e2e_seconds: Sequence[float],
) -> dict:
    """并发压测吞吐与延迟分布报告。"""
    rep = latency_report(e2e_seconds)
    rep.update(
        {
            "concurrency": int(concurrency),
            "submitted_n": int(n),
            "wall_seconds": round(float(wall_seconds), 3),
            "qps": round(n / wall_seconds, 3) if wall_seconds > 0 else 0.0,
        }
    )
    return rep


def paired_delta(
    baseline: Sequence[float],
    current: Sequence[float],
    n_boot: int = DEFAULT_BOOTSTRAP,
    seed: int = DEFAULT_SEED,
    higher_is_better: bool = True,
    min_pairs: int = 5,
) -> dict:
    """配对 bootstrap：同一批用例两次运行的差值，是否显著偏离 0。

    为什么不比"固定阈值差"：检索打分与 judge 判定都带方差。本项目 49 例检索集上
    hit@1 的 95% 置信区间宽达 0.245，也就是说 ±0.24 的自然抖动完全正常；用
    "跌了就算回归"会在正常波动时反复误报，几次之后门禁就没人看了。
    配对做差能消掉"用例本身难易"这一层方差，只保留同一用例前后真实的变化。

    判定：差值的 95% 置信区间整体落在 0 的一侧才算显著。区间跨 0 → stable。
    """
    a = np.asarray(list(baseline), dtype="float64")
    b = np.asarray(list(current), dtype="float64")
    n = int(min(a.size, b.size))
    if n < min_pairs:
        return {
            "n": n,
            "delta": None,
            "ci95_low": None,
            "ci95_high": None,
            "significant": False,
            "verdict": "insufficient_data",
        }
    d = b[:n] - a[:n]
    mean_d = float(d.mean())
    if n_boot <= 0:
        return {
            "n": n,
            "delta": mean_d,
            "ci95_low": None,
            "ci95_high": None,
            "significant": False,
            "verdict": "no_ci",
        }
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, n, size=(n_boot, n))
    boots = d[idx].mean(axis=1)
    lo, hi = float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))
    worse = hi < 0 if higher_is_better else lo > 0
    better = lo > 0 if higher_is_better else hi < 0
    return {
        "n": n,
        "delta": mean_d,
        "ci95_low": lo,
        "ci95_high": hi,
        "significant": bool(worse or better),
        "verdict": "regression" if worse else ("improved" if better else "stable"),
    }
