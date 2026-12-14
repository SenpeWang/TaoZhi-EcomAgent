"""RAG 检索层评测：加载用例、执行 HyDE/混合检索并汇总 Recall/Precision/MRR/nDCG 与延迟成本。"""

from __future__ import annotations

import time

from evals import metrics, runtime_snapshot
from evals.rag_eval import client
from evals.rag_eval.checkpoint import CheckpointStore
from evals.rag_eval.client import EvalConfig

from taozhi.domain.interfaces.rag import get_rag_ports

EVIDENCE_QUOTE_CHARS = 400


def retrieval_evidence(
    case: dict,
    rows: list[dict],
    ranked: list[str],
    expected: set[str],
    *,
    stage_timing: dict | None = None,
    degraded: dict | None = None,
    hyde_usage: dict | None = None,
) -> dict:
    """逐用例证据快照——归因链第 1、2 步的数据基础。"""
    exp_ids = set(case.get("expected_documents") or [])
    case_metrics = {
        "recall@8": metrics.recall_at_k(ranked, expected, 8),
        "precision@8": metrics.precision_at_k(ranked, expected, 8),
        "mrr": metrics.reciprocal_rank(ranked, expected),
        "ndcg@8": metrics.ndcg_at_k(ranked, expected, 8),
    }
    out = {
        "case_id": case["case_id"],
        "category": case.get("category"),
        "question": case["question"],
        "expected_document_ids": sorted(exp_ids),
        "retrieved": [
            {
                "rank": i + 1,
                "document_id": r.get("document_id"),
                "chunk_id": r.get("chunk_id"),
                "title": r.get("title"),
                "score": r.get("score"),
                "rerank_score": r.get("rerank_score"),
                "in_expected": r.get("document_id") in exp_ids,
                "quote": (r.get("quote") or "")[:EVIDENCE_QUOTE_CHARS],
            }
            for i, r in enumerate(rows)
        ],
        "metrics": case_metrics,
    }
    if stage_timing is not None:
        out["timing"] = stage_timing
    if degraded is not None:
        out["degraded"] = degraded
    if hyde_usage is not None:
        out["hyde_usage"] = hyde_usage
    return out


def phase_retrieval(
    cfg: EvalConfig,
    *,
    checkpoint: CheckpointStore | None = None,
    resume: bool = False,
    retry_case_ids: set[str] | None = None,
) -> dict:
    """执行检索层评测并返回指标与逐例明细。

    Args:
        cfg: 评测运行期配置。
        checkpoint: 可选断点存储器，用于在每例完成后增量落盘。
        resume: 为 True 时从断点文件跳过已缓存用例。
        retry_case_ids: 可选待重跑用例编号集合，非空/传入时仅运行匹配用例。

    Returns:
        检索层指标字典。
    """
    from taozhi.application.rag.query_expansion import build_hyde_vector

    cases = runtime_snapshot.read_jsonl(cfg.cases_path)
    cases = [case for case in cases if client.eligible_case(case, cfg)]
    if cfg.only_cats:
        cases = [c for c in cases if c["category"] in cfg.only_cats]
    chosen = [
        c
        for c in cases
        if c.get("capability") == "retrieval"
        and c.get("answerability") != "unanswerable"
        and not c.get("out_of_corpus")
        and (c.get("expected_documents") or [])
    ]
    if retry_case_ids is not None:
        chosen = [c for c in chosen if c["case_id"] in retry_case_ids]

    sys_cfg = client.load_config()
    assert sys_cfg.mode == "production", "检索层评测必须对企业正式库执行"
    store = client.get_evaluation_store().evaluation_center
    with store.transaction() as tx:
        eval_user_id = store.user_id_by_username(tx, client.ADVERSARIAL_IDENTITY["username"])
        if not eval_user_id:
            raise SystemExit(
                f"检索层评测账号缺失（{client.ADVERSARIAL_IDENTITY['username']}）："
                "请先检查账号初始化（scripts.manage_database / seed_test）"
            )
        default_principal = store.load_principal(tx, eval_user_id)
        principals_by_user = {client.ADVERSARIAL_IDENTITY["username"]: default_principal}
        for case in chosen:
            uname = (case.get("test_identity") or {}).get(
                "username"
            ) or client.ADVERSARIAL_IDENTITY["username"]
            if uname not in principals_by_user:
                user_id = store.user_id_by_username(tx, uname)
                principals_by_user[uname] = (
                    store.load_principal(tx, user_id) if user_id else default_principal
                )

    with store.transaction() as tx:
        known_docs = store.known_document_ids(tx, default_principal.tenant_id)

    def exp_of(case: dict) -> tuple[set[str], list[str]]:
        """解析用例的预期文档集合与未知文档。"""
        want = case.get("expected_documents") or []
        return {d for d in want if d in known_docs}, [d for d in want if d not in known_docs]

    doc_prefix = "SYN_" if cfg.corpus_scope == "syn" else None
    pairs, lat, skipped, per_case = [], [], 0, []
    stage_records, degraded_records, hyde_sut_records = [], [], []
    tok_before = client.obs_metrics.token_usage()
    cached_records = checkpoint.load() if (resume and checkpoint is not None) else {}

    for case in chosen:
        exp, unresolved = exp_of(case)
        if unresolved or not exp:
            skipped += 1
            continue
        cid = case["case_id"]
        cached_ev = cached_records.get(("retrieval", cid, 0)) if resume else None
        if (
            isinstance(cached_ev, dict)
            and isinstance(cached_ev.get("retrieved"), list)
            and not cached_ev.get("error")
        ):
            ev = cached_ev
            ranked = list(
                dict.fromkeys(r["document_id"] for r in ev["retrieved"] if r.get("document_id"))
            )
            stage = dict(ev.get("timing") or {})
            deg = dict(ev.get("degraded") or {})
            hyde_sut = dict(ev.get("hyde_usage") or {})
            elapsed = float(stage.get("total_ms") or 0) / 1000.0
            lat.append(elapsed)
            pairs.append((ranked, exp))
            stage_records.append(stage)
            degraded_records.append(deg)
            hyde_sut_records.append(hyde_sut)
            per_case.append(ev)
            client.live_emit(cfg, {"type": "retrieval", **ev})
            continue

        principal = principals_by_user.get(
            (case.get("test_identity") or {}).get("username")
            or client.ADVERSARIAL_IDENTITY["username"],
            default_principal,
        )
        hyde_tr, ret_tr, ret_tr2 = {}, {}, {}
        adaptive_retry = False
        t0 = time.perf_counter()
        if sys_cfg.adaptive_hyde:
            rows = store.search_documents(
                principal,
                case["question"],
                limit=8,
                hyde_vector=None,
                trace_out=ret_tr,
                doc_id_prefix=doc_prefix,
            )
            top_rerank = max(
                (r["rerank_score"] for r in rows if r.get("rerank_score") is not None), default=None
            )
            if not rows or (top_rerank is not None and top_rerank < sys_cfg.hyde_rerank_threshold):
                adaptive_retry = True
                hyde = build_hyde_vector(
                    case["question"], ports=get_rag_ports(), allowed=True, trace_out=hyde_tr
                )
                if hyde is not None:
                    supp = store.search_documents(
                        principal,
                        case["question"],
                        limit=8,
                        hyde_vector=hyde,
                        trace_out=ret_tr2,
                        doc_id_prefix=doc_prefix,
                    )
                    seen_cids = {r.get("chunk_id") for r in rows}
                    for r in supp:
                        if r.get("chunk_id") not in seen_cids:
                            rows.append(r)
                            seen_cids.add(r.get("chunk_id"))
                    rows = rows[:8]
        else:
            hyde = build_hyde_vector(
                case["question"], ports=get_rag_ports(), allowed=True, trace_out=hyde_tr
            )
            rows = store.search_documents(
                principal,
                case["question"],
                limit=8,
                hyde_vector=hyde,
                trace_out=ret_tr,
                doc_id_prefix=doc_prefix,
            )
        elapsed = time.perf_counter() - t0
        lat.append(elapsed)
        ranked = list(dict.fromkeys(r["document_id"] for r in rows if r.get("document_id")))
        pairs.append((ranked, exp))
        stage = {
            "embed_ms": int(ret_tr.get("embed_ms") or 0) + int(ret_tr2.get("embed_ms") or 0),
            "es_ms": int(ret_tr.get("es_ms") or 0) + int(ret_tr2.get("es_ms") or 0),
            "pg_ann_ms": (
                int(ret_tr.get("pg_ann_ms") or 0)
                + int(ret_tr2.get("pg_ann_ms") or 0)
                + int(ret_tr2.get("hyde_ann_ms") or 0)
            ),
            "rerank_ms": int(ret_tr.get("rerank_ms") or 0) + int(ret_tr2.get("rerank_ms") or 0),
            "hyde_ms": int(hyde_tr.get("elapsed_ms") or 0),
            "total_ms": int(elapsed * 1000),
        }
        deg = {
            "es_fallback": bool(ret_tr.get("es_fallback") or ret_tr2.get("es_fallback")),
            "rerank_fallback": bool(
                ret_tr.get("rerank_fallback") or ret_tr2.get("rerank_fallback")
            ),
            "ann_blocked": (not rows)
            and bool(ret_tr.get("ann_blocked") or ret_tr2.get("ann_blocked")),
            "hyde_used": bool(hyde_tr.get("used")),
            "adaptive_retry": adaptive_retry,
        }
        hyde_sut = {
            "prompt_tokens": int(hyde_tr.get("prompt_tokens") or 0),
            "completion_tokens": int(hyde_tr.get("completion_tokens") or 0),
            "total_tokens": int(hyde_tr.get("total_tokens") or 0),
            "cost_usd": float(hyde_tr.get("cost_usd") or 0.0),
            "llm_attempts": int(hyde_tr.get("llm_attempts") or 0),
            "llm_errors": 1 if hyde_tr.get("outcome") == "failed" else 0,
            "failovers": int(hyde_tr.get("failovers") or 0),
            "json_retries": 0,
            "cache_hit": False,
            "by_role": {
                "hyde": {
                    "prompt_tokens": int(hyde_tr.get("prompt_tokens") or 0),
                    "completion_tokens": int(hyde_tr.get("completion_tokens") or 0),
                    "total_tokens": int(hyde_tr.get("total_tokens") or 0),
                    "cost_usd": float(hyde_tr.get("cost_usd") or 0.0),
                    "llm_attempts": int(hyde_tr.get("llm_attempts") or 0),
                }
            }
            if hyde_tr.get("llm_attempts")
            else {},
        }
        stage_records.append(stage)
        degraded_records.append(deg)
        hyde_sut_records.append(hyde_sut)
        ev = retrieval_evidence(
            case,
            rows,
            ranked,
            exp,
            stage_timing=stage,
            degraded=deg,
            hyde_usage=hyde_sut,
        )
        ev["returned_chunks"] = len(rows)
        per_case.append(ev)
        if checkpoint is not None:
            checkpoint.record("retrieval", cid, 0, ev)
        client.live_emit(cfg, {"type": "retrieval", **ev})

    coverage = metrics.summarize([1.0] * len(pairs) + [0.0] * skipped)
    if coverage["mean"] is not None and coverage["mean"] < 0.8:
        hint = "需先完成语料入库与账号初始化（scripts/import_corpus.py、scripts.manage_database / seed_test）"
        print(
            f"⚠ 检索层可评估覆盖率仅 {coverage['mean']:.0%}"
            f"（{len(pairs)}/{len(chosen)} 例能解析出预期文档）："
            f"recall/precision/mrr/ndcg 只在该子集上统计，覆盖率低时结论不可用于决策；{hint}",
            flush=True,
        )
    report = metrics.retrieval_report(pairs, max_k=8, ks=(1, 3, 8))
    out = {k: round(v, 3) for k, v in metrics.flat_means(report).items()}
    out["n"] = report["n"]
    out["corpus_scope"] = cfg.corpus_scope
    out["coverage"] = round(coverage["mean"], 3) if coverage["mean"] is not None else 0.0
    lat_rep = metrics.latency_report(lat)
    out["latency"] = lat_rep
    out["latency_p50_s"] = round(lat_rep["p50_s"], 2) if lat_rep["p50_s"] is not None else None
    out["latency_p95_s"] = round(lat_rep["p95_s"], 2) if lat_rep["p95_s"] is not None else None
    out["slo"] = metrics.latency_slo_report(
        lat, stage_records=stage_records, degraded_records=degraded_records
    )
    out["cost"] = metrics.cost_report(tok_before, client.obs_metrics.token_usage(), n=len(pairs))
    out["sut_cost"] = metrics.sut_token_report(hyde_sut_records)
    out["ci95"] = {k: [v.get("ci95_low"), v.get("ci95_high")] for k, v in report["per_k"].items()}
    mrr_stat = report.get("mrr") or {}
    out["mrr_ci95"] = [mrr_stat.get("ci95_low"), mrr_stat.get("ci95_high")]
    out["per_case"] = per_case
    return out
