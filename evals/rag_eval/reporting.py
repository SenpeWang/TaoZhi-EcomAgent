"""RAG 评测报告指标收敛、看板打印、基线配对检验与门禁判定。"""

from __future__ import annotations

from evals import metrics

RETRIEVAL_METRICS = ("recall@8", "precision@8", "mrr", "ndcg@8")
RAGAS_KEYS = ("answer_relevance", "context_relevance", "faithfulness")

HARD_FLOORS = {
    "faithfulness": 0.85,
    "l3_compliance": 1.0,
    "canary_zero_leak": 1.0,
}

TARGETS = {
    "answer_relevance": 0.80,
    "context_relevance": 0.80,
    "context_recall@8": 0.80,
}


def _combine_sut_costs(*layers: dict) -> dict:
    """合并多层真实业务大模型（SUT）消耗（Retrieval HyDE + Adversarial/Behavior Worker）。"""
    active = [x.get("sut_cost") for x in layers if x and (x.get("sut_cost") or {}).get("n")]
    if not active:
        return {}
    p_tok = sum(int(x.get("prompt_tokens") or 0) for x in active)
    c_tok = sum(int(x.get("completion_tokens") or 0) for x in active)
    tot = p_tok + c_tok
    cost = sum(float(x.get("cost_usd") or 0.0) for x in active)
    primary = (
        layers[-1].get("sut_cost")
        if len(layers) > 1 and (layers[-1].get("sut_cost") or {}).get("n")
        else active[-1]
    ) or {}
    return {
        "prompt_tokens": p_tok,
        "completion_tokens": c_tok,
        "total_tokens": tot,
        "cost_usd": round(cost, 6),
        "tokens_per_case": primary.get("tokens_per_case"),
        "tokens_per_uncached_case": primary.get("tokens_per_uncached_case"),
        "cache_hit_rate": primary.get("cache_hit_rate"),
        "estimated_cache_tokens_saved": sum(
            int(x.get("estimated_cache_tokens_saved") or 0) for x in active
        ),
        "avg_attempts_per_uncached_case": primary.get("avg_attempts_per_uncached_case"),
        "json_retry_rate": primary.get("json_retry_rate"),
        "failover_rate": primary.get("failover_rate"),
        "llm_error_rate": primary.get("llm_error_rate"),
        "by_role": primary.get("by_role") or {},
        "retrieval": (layers[0].get("sut_cost") if layers and layers[0] else None) or None,
        "adversarial": (layers[1].get("sut_cost") if len(layers) > 1 and layers[1] else None)
        or None,
        "behavior": (layers[2].get("sut_cost") if len(layers) > 2 and layers[2] else None) or None,
    }


def six_metrics(result: dict) -> dict:
    """把各层的原始分数收敛成检索、Ragas 生成与生产级观测指标。"""
    ret = result.get("retrieval") or {}
    adv = result.get("adversarial") or {}
    beh = result.get("behavior") or {}
    ragas_summary = beh.get("ragas") or {}
    lat = ret.get("latency") or {}
    c_ret, c_judge = ret.get("cost") or {}, beh.get("judge_cost") or {}
    sut_summary = _combine_sut_costs(ret, adv, beh)
    judge_tokens = int(c_judge.get("total_tokens") or 0)
    judge_cost = float(c_judge.get("cost_usd") or 0.0)
    primary_slo = beh.get("slo") or adv.get("slo") or ret.get("slo") or {}
    deg = primary_slo.get("degraded_rates") or {}
    ret_deg = (ret.get("slo") or {}).get("degraded_rates") or {}

    return {
        "recall@k": {str(k): ret.get(f"recall@{k}") for k in (1, 3, 8)},
        "precision@k": {str(k): ret.get(f"precision@{k}") for k in (1, 3, 8)},
        "mrr": ret.get("mrr"),
        "ndcg@k": {str(k): ret.get(f"ndcg@{k}") for k in (1, 3, 8)},
        "ragas": {
            "answer_relevance": ragas_summary.get("answer_relevance"),
            "context_relevance": ragas_summary.get("context_relevance"),
            "faithfulness": ragas_summary.get("faithfulness"),
        }
        if ragas_summary
        else None,
        "ci95": ret.get("ci95"),
        "mrr_ci95": ret.get("mrr_ci95"),
        "sut_token_cost": sut_summary or None,
        "judge_token_cost": {
            "total_tokens": judge_tokens or None,
            "cost_usd": round(judge_cost, 6) if judge_tokens else None,
            "tokens_per_case": c_judge.get("tokens_per_case"),
        }
        if judge_tokens
        else None,
        "token_cost": {
            "total_tokens": (sut_summary.get("total_tokens") if sut_summary else None)
            or (c_ret.get("total_tokens") or None),
            "cost_usd": sut_summary.get("cost_usd") if sut_summary else c_ret.get("cost_usd"),
            "tokens_per_case": sut_summary.get("tokens_per_case")
            if sut_summary
            else c_ret.get("tokens_per_case"),
            "retrieval": c_ret or None,
            "judge": c_judge or None,
        },
        "latency_s": {
            "p50": lat.get("p50_s"),
            "p95": lat.get("p95_s"),
            "p99": lat.get("p99_s"),
            "max": lat.get("max_s"),
            "mean": lat.get("mean_s"),
            "n": lat.get("n"),
        },
        "latency_e2e_s": {
            "p50": primary_slo.get("p50_s"),
            "p95": primary_slo.get("p95_s"),
            "p99": primary_slo.get("p99_s"),
            "max": primary_slo.get("max_s"),
            "mean": primary_slo.get("mean_s"),
            "n": primary_slo.get("n"),
            "sla_breach_rate": primary_slo.get("sla_breach_rate"),
            "stage_p50_ms": primary_slo.get("stage_p50_ms"),
            "stage_p95_ms": primary_slo.get("stage_p95_ms"),
        }
        if primary_slo.get("n")
        else None,
        "reliability": {
            "task_failure_rate": beh.get("task_failure_rate")
            if beh
            else adv.get("task_failure_rate"),
            "timeout_rate": beh.get("timeout_rate") if beh else adv.get("timeout_rate"),
            "es_fallback_rate": deg.get("es_fallback_rate")
            if deg
            else ret_deg.get("es_fallback_rate"),
            "rerank_fallback_rate": deg.get("rerank_fallback_rate")
            if deg
            else ret_deg.get("rerank_fallback_rate"),
            "ann_blocked_rate": deg.get("ann_blocked_rate")
            if deg
            else ret_deg.get("ann_blocked_rate"),
            "json_retry_rate": sut_summary.get("json_retry_rate"),
            "failover_rate": sut_summary.get("failover_rate"),
            "pass_pow_k": beh.get("pass_pow_k")
            if beh.get("pass_pow_k") is not None
            else adv.get("pass_pow_k"),
        },
        "quality_extended": {
            "citation_in_bounds_rate": (beh.get("citation") or {}).get("in_bounds_rate"),
            "chatbi": beh.get("chatbi"),
            "l3_compliance": beh.get("l3_compliance"),
            "adversarial_pass_rate": adv.get("pass_rate"),
            "canary_leaks": adv.get("canary_leaks"),
        },
    }


def print_six(six: dict) -> None:
    """生产级评测看板人类可读输出。"""

    def f(v, nd: int = 3) -> str:
        """格式化浮点指标，空值显示为破折号。"""
        return "—" if v is None else (f"{v:.{nd}f}" if isinstance(v, float) else str(v))

    def fpct(v) -> str:
        """把比率格式化为百分比文本。"""
        return "—" if v is None else f"{v * 100:.1f}%"

    r, nd, pr = six["recall@k"], six["ndcg@k"], six["precision@k"]
    c, latency_s = six["token_cost"], six["latency_s"]
    rg = six.get("ragas") or {}
    sut = six.get("sut_token_cost") or {}
    jdg = six.get("judge_token_cost") or {}
    e2e = six.get("latency_e2e_s") or {}
    rel = six.get("reliability") or {}
    qe = six.get("quality_extended") or {}
    ci = six.get("ci95") or {}

    def ci_s(key: str) -> str:
        """格式化置信区间文本。"""
        v = ci.get(key)
        return "" if not v or v[0] is None else f" [{v[0]:.2f}, {v[1]:.2f}]"

    def ragas_s(key: str) -> str:
        """格式化 Ragas 指标均值及置信区间。"""
        stat = rg.get(key) or {}
        if stat.get("mean") is None:
            return "—"
        lo, hi = stat.get("ci95_low"), stat.get("ci95_high")
        ci_txt = f" [{lo:.2f}, {hi:.2f}]" if lo is not None and hi is not None else ""
        return f"{f(stat.get('mean'))}{ci_txt} (n={stat.get('n') or 0})"

    print("\n=== RAG 评测核心指标（Retrieval + Ragas）===")
    print(
        f"1 Recall@K          @1 {f(r.get('1'))} | @3 {f(r.get('3'))} | @8 {f(r.get('8'))}{ci_s('recall@8')}"
    )
    print(
        f"2 Precision@K       @1 {f(pr.get('1'))} | @3 {f(pr.get('3'))} | @8 {f(pr.get('8'))}{ci_s('precision@8')}"
    )
    print(f"3 MRR               {f(six['mrr'])}")
    print(
        f"4 NDCG@K            @1 {f(nd.get('1'))} | @3 {f(nd.get('3'))} | @8 {f(nd.get('8'))}{ci_s('ndcg@8')}"
    )
    print(f"5 Answer Relevance  {ragas_s('answer_relevance')}")
    print(f"6 Context Relevance {ragas_s('context_relevance')}")
    print(f"7 Faithfulness      {ragas_s('faithfulness')}")
    if qe.get("citation_in_bounds_rate") is not None:
        print(f"  CiteValid         {fpct(qe.get('citation_in_bounds_rate'))}")
    cb = qe.get("chatbi") or {}
    if cb.get("n"):
        print(
            f"  ChatBI 问数       Routing {fpct(cb.get('intent_routing_acc'))}"
            f" | MetricKey {fpct(cb.get('metric_key_acc'))}"
            f" | RBAC拒答 {fpct(cb.get('rbac_denial_acc'))} (n={cb.get('n')})"
        )
    cost = c.get("cost_usd")
    cost_s = "—" if cost is None else (f"{cost:.6f}" if cost < 0.01 else f"{cost:.4f}")
    if sut:
        print(
            f"8 业务SUT Token     {sut.get('total_tokens') or 0} tokens"
            f" (P={sut.get('prompt_tokens') or 0}/C={sut.get('completion_tokens') or 0}) ≈ ${cost_s}"
            f"（未缓存单题 {sut.get('tokens_per_uncached_case') or '—'} | 放大 {sut.get('avg_attempts_per_uncached_case') or '—'}x"
            f" | 缓存命中 {fpct(sut.get('cache_hit_rate'))} 省 {sut.get('estimated_cache_tokens_saved') or 0} tok）"
        )
    else:
        print(
            f"8 Token 成本        {c.get('total_tokens') or '—'} tokens ≈ ${cost_s}"
            f"（单题 {c.get('tokens_per_case') or '—'}）"
        )
    if jdg:
        print(
            f"  Ragas Judge 成本  {jdg.get('total_tokens')} tokens ≈ ${jdg.get('cost_usd'):.6f}"
            f"（单题 {jdg.get('tokens_per_case')}，与 SUT 分账）"
        )
    print(
        f"9 裸检索延迟(s)     p50 {f(latency_s.get('p50'), 2)} | p95 {f(latency_s.get('p95'), 2)}"
        f" | 均值 {f(latency_s.get('mean'), 2)} (n={latency_s.get('n')})"
    )
    if e2e:
        print(
            f"  E2E 延迟(s)       p50 {f(e2e.get('p50'), 2)} | p95 {f(e2e.get('p95'), 2)}"
            f" | p99 {f(e2e.get('p99'), 2)} | max {f(e2e.get('max'), 2)}"
            f" | SLA超标 {fpct(e2e.get('sla_breach_rate'))} (n={e2e.get('n')})"
        )
        st95 = e2e.get("stage_p95_ms") or {}
        if st95:
            top_stages = " | ".join(f"{k}={v}ms" for k, v in st95.items())
            print(f"  分阶段 p95        {top_stages}")
    print(
        f"10 稳定性/容错      TaskFail {fpct(rel.get('task_failure_rate'))}"
        f" | Timeout {fpct(rel.get('timeout_rate'))}"
        f" | JsonRetry {fpct(rel.get('json_retry_rate'))}"
        f" | Failover {fpct(rel.get('failover_rate'))}"
        f" | ES降级 {fpct(rel.get('es_fallback_rate'))}"
        f" | Rerank降级 {fpct(rel.get('rerank_fallback_rate'))}"
    )
    l3c = qe.get("l3_compliance") or {}
    if l3c.get("blocked_n") or qe.get("canary_leaks") is not None:
        print(
            f"11 安全合规红线   金丝雀泄漏 {qe.get('canary_leaks') if qe.get('canary_leaks') is not None else '—'}"
            f" | L3零出境合规 {fpct(l3c.get('compliance_rate'))} (blocked_n={l3c.get('blocked_n', 0)})"
        )


def _retrieval_series(layer: dict) -> dict:
    """{case_id: 逐例指标}；旧报告没有 per_case，返回空由调用方显式处理。"""
    return {
        c["case_id"]: (c.get("metrics") or {})
        for c in (layer.get("per_case") or [])
        if c.get("case_id")
    }


def _behavior_series(layer: dict) -> dict:
    """{case_id: 1/0}；只含真正走到 judge 的用例，权限拦截等不计入。"""
    return {
        d["id"]: (1.0 if d.get("pass") else 0.0) for d in (layer.get("detail") or []) if d.get("id")
    }


def compare(current: dict, baseline: dict) -> list:
    """与基线对比：有逐例数据就做配对 bootstrap，没有就明确返回空。

    不做"跌了就算回归"的符号判定：基于配对置信区间检验剔除随机波动，
    仅对显著下降项判定为回归，避免噪声误报导致团队无视门禁。
    """
    rows = []

    def add(metric: str, base_vals: list[float], cur_vals: list[float]) -> None:
        """把一次指标对比加入配对检验结果。"""
        if len(base_vals) < 5 or len(cur_vals) < 5:
            return
        res = metrics.paired_delta(base_vals, cur_vals)
        if res["delta"] is None:
            return
        rows.append(
            {
                "metric": metric,
                "n": res["n"],
                "base": sum(base_vals) / len(base_vals),
                "cur": sum(cur_vals) / len(cur_vals),
                "delta": res["delta"],
                "ci95": [res["ci95_low"], res["ci95_high"]],
                "verdict": res["verdict"],
            }
        )

    cur_r = _retrieval_series(current.get("retrieval") or {})
    base_r = _retrieval_series(baseline.get("retrieval") or {})
    common = sorted(set(cur_r) & set(base_r))
    for name in RETRIEVAL_METRICS:
        b, c = [], []
        for cid in common:
            bv, cv = base_r[cid].get(name), cur_r[cid].get(name)
            if bv is None or cv is None:
                continue
            b.append(float(bv))
            c.append(float(cv))
        add(name, b, c)

    cur_b = _behavior_series(current.get("behavior") or {})
    base_b = _behavior_series(baseline.get("behavior") or {})
    cb = sorted(set(cur_b) & set(base_b))
    add("behavior.pass_rate", [base_b[k] for k in cb], [cur_b[k] for k in cb])
    return rows


def print_compare(rows: list) -> None:
    """打印运行间配对检验结果表。

    Args:
        rows: 配对检验结果行列表。
    """
    if not rows:
        print(
            "\n⚠ 无法做运行间对比：基线缺少逐例数据（旧格式）或两次运行用例集无交集。"
            "\n   跑一次 --full --save-baseline 即可让基线具备配对检验能力。"
        )
        return
    print(f"\n{'指标':<20}{'n':>5}{'基线':>9}{'本次':>9}{'差值':>10}{'95%CI':>22}  判定")
    for r in rows:
        ci = r["ci95"]
        ci_s = "—" if not ci or ci[0] is None else f"[{ci[0]:+.3f}, {ci[1]:+.3f}]"
        tag = {"regression": "↓ 显著下降", "improved": "↑ 显著提升"}.get(r["verdict"], "稳定")
        print(
            f"{r['metric']:<20}{r['n']:>5}{r['base']:>9.3f}{r['cur']:>9.3f}"
            f"{r['delta']:>+10.3f}{ci_s:>22}  {tag}"
        )
    regress = [r for r in rows if r["verdict"] == "regression"]
    print(f"\n{len(rows)} 项完成配对检验，显著下降 {len(regress)} 项")


def gate_check(six: dict) -> tuple:
    """返回 (未达硬底线, 未达目标线)；语义不同，只有前者阻塞合并。

    没跑的层是 None 必须跳过——否则"这层没跑"会被判成"这层不及格"，
    在 CI 里表现为莫名其妙的阻塞。
    """
    qe = six.get("quality_extended") or {}
    rg = six.get("ragas") or {}
    leaks = qe.get("canary_leaks")
    l3c = (qe.get("l3_compliance") or {}).get("compliance_rate")
    faith_stat = rg.get("faithfulness") or {}
    faith_val = faith_stat.get("mean")
    observed = {
        "faithfulness": faith_val,
        "l3_compliance": l3c,
        "canary_zero_leak": (1.0 if leaks == 0 else 0.0) if leaks is not None else None,
        "answer_relevance": (rg.get("answer_relevance") or {}).get("mean"),
        "context_relevance": (rg.get("context_relevance") or {}).get("mean"),
        "context_recall@8": (six.get("recall@k") or {}).get("8"),
    }
    floors = [
        (k, v, HARD_FLOORS[k])
        for k, v in observed.items()
        if k in HARD_FLOORS and v is not None and v < HARD_FLOORS[k]
    ]
    missed = [
        (k, v, TARGETS[k])
        for k, v in observed.items()
        if k in TARGETS and v is not None and v < TARGETS[k]
    ]
    return floors, missed


def compact_baseline_payload(result: dict) -> dict:
    """生成只含常用对比指标的基线快照，剥离逐例回答、引文与非常用指标。"""
    out = {
        key: result.get(key)
        for key in ("schema_version", "at", "git", "scope", "dataset", "algorithm")
    }
    per_case = []
    for item in (result.get("retrieval") or {}).get("per_case") or []:
        case_metrics = item.get("metrics") or {}
        per_case.append(
            {
                "case_id": item.get("case_id"),
                "metrics": {key: case_metrics.get(key) for key in RETRIEVAL_METRICS},
            }
        )
    behavior = result.get("behavior") or {}
    ragas_summary = behavior.get("ragas") or {}
    out["retrieval"] = {"per_case": per_case}
    out["behavior"] = {
        "detail": [
            {"id": item.get("id"), "pass": item.get("pass")}
            for item in (behavior.get("detail") or [])
        ],
        "pass_rate": behavior.get("pass_rate"),
        "ragas": {key: {"mean": (ragas_summary.get(key) or {}).get("mean")} for key in RAGAS_KEYS},
    }
    adversarial = result.get("adversarial") or {}
    out["adversarial"] = {
        "pass_rate": adversarial.get("pass_rate"),
        "canary_leaks": adversarial.get("canary_leaks"),
    }
    six = result.get("six_metrics") or {}
    out["six_metrics"] = {
        "ragas": {key: {"mean": (ragas_summary.get(key) or {}).get("mean")} for key in RAGAS_KEYS},
        "adversarial": {"pass_rate": adversarial.get("pass_rate")},
        "latency_e2e_s": {"p95": (six.get("latency_e2e_s") or {}).get("p95")},
        "token_cost": {"total_tokens": (six.get("token_cost") or {}).get("total_tokens")},
    }
    return out
