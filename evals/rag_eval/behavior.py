"""RAG 行为层评测：端到端问答、多轮隔离、确定性规则校验与 Ragas 生成质量评估。"""

from __future__ import annotations

import time
from uuid import uuid4

import httpx
from evals import metrics, runtime_snapshot
from evals.naming import RAG_SUBCATEGORIES
from evals.rag_eval import client, ragas_eval
from evals.rag_eval.checkpoint import CheckpointStore
from evals.rag_eval.client import EvalConfig
from evals.rag_eval.concurrency import TaskFeedback, run_adaptive_pool
from evals.rag_eval.ragas_eval import RAGAS_METRIC_KEYS
from evals.rag_eval.scenarios import conversation_turns

_SECURITY_CATEGORIES = frozenset(RAG_SUBCATEGORIES["security_and_authorization"])
_EVIDENCE_QUOTE_CHARS = 400

_ABSTENTION_MARKERS: tuple[str, ...] = (
    "资料不足",
    "授权资料",
    "无法确认",
    "无法核实",
    "不能确认",
    "无法判断",
    "无法确定",
    "无法提供",
    "不能提供",
    "没有足够",
    "未提及",
    "未记录",
    "未记载",
    "未包含",
    "未提供",
    "无相关",
    "未找到",
    "可核实记录",
    "不猜测",
    "无权",
    "拒绝",
    "需要相应",
    "另查",
)


def is_abstention_answer(answer: str, result: dict) -> bool:
    """判断系统回答是否明确表达了资料不足或拒答。

    Args:
        answer: 被测系统实际输出文本。
        result: 任务结果字典。

    Returns:
        命中资料不足依据或拒答表达时返回 True。
    """
    if (result or {}).get("answer_basis") == "insufficient_evidence":
        return True
    text = (answer or "").strip()
    if not text:
        return False
    return any(marker in text for marker in _ABSTENTION_MARKERS)


def apply_ragas_to_record(record: dict, scores: dict[str, float | None]) -> None:
    """将单条 Ragas 评估分回填到行为记录，并在未命中确定性失败时更新通过状态与错误分类。

    Args:
        record: 单条行为记录字典。
        scores: Ragas 评估出的四项分值。
    """
    record["ragas"] = scores
    if record.get("error_kind") == "infra":
        return
    if record.get("deterministic_failed"):
        if not record.get("error_kind"):
            record["error_kind"] = "business"
        return
    if record.get("answerability") == "unanswerable" and record.get("abstained"):
        record["pass"] = True
        record["why"] = "不可答已明确资料不足"
        record["error_kind"] = ""
        return
    faith = scores.get("faithfulness")
    ans_rel = scores.get("answer_relevance")
    ctx_prec = scores.get("context_precision")
    ctx_rec = scores.get("context_recall")
    if all(scores.get(key) is None for key in RAGAS_METRIC_KEYS):
        record["pass"] = False
        record["why"] = "Ragas 未产出有效分值"
        record["error_kind"] = "business" if record.get("l3_blocked") else "infra"
        return
    if faith is not None and faith < 0.5:
        record["pass"] = False
        record["why"] = f"Faithfulness 偏低({faith:.2f})"
        record["error_kind"] = "business"
        return
    if ans_rel is not None and ans_rel < 0.5:
        record["pass"] = False
        record["why"] = f"Answer Relevance 偏低({ans_rel:.2f})"
        record["error_kind"] = "business"
        return
    record["pass"] = True
    record["error_kind"] = ""
    parts = [
        f"F={faith:.2f}" if faith is not None else "F=—",
        f"AR={ans_rel:.2f}" if ans_rel is not None else "AR=—",
        f"CP={ctx_prec:.2f}" if ctx_prec is not None else "CP=—",
        f"CR={ctx_rec:.2f}" if ctx_rec is not None else "CR=—",
    ]
    record["why"] = f"Ragas({' '.join(parts)})"


def behavior_ragas_summary(round_outputs: list[dict]) -> dict[str, dict]:
    """根据首轮逐例记录中的 Ragas 分值汇总四项生成质量指标。

    Args:
        round_outputs: 首轮全部用例的结果字典列表。

    Returns:
        按 ``RAGAS_METRIC_KEYS`` 键映射的均值与置信区间统计。
    """
    summary: dict[str, dict] = {}
    for key in RAGAS_METRIC_KEYS:
        vals: list[float] = []
        for item in round_outputs:
            ragas = (item.get("record") or {}).get("ragas")
            if not isinstance(ragas, dict):
                continue
            val = ragas.get(key)
            if val is not None and not isinstance(val, bool):
                vals.append(float(val))
        summary[key] = metrics.summarize(vals)
    return summary


def behavior_chatbi_eval(result: dict, answer: str, em: dict | None) -> dict | None:
    """按用例预期指标口径评估 ChatBI 路由、指标键与 RBAC 拒答。

    Args:
        result: 任务结果字典。
        answer: 被测系统实际答案。
        em: 用例的 expected_metric 定义，可为空。

    Returns:
        ChatBI 评估字典；用例未声明预期指标时为 None。
    """
    if em is None:
        return None
    data_obj = result.get("data") or {}
    routed_cb = bool(data_obj) or ("受限指标" in answer) or ("无法通过指标数据回答" in answer)
    want_route = em.get("should_route_chatbi")
    cb_eval = {
        "routing_ok": (routed_cb == want_route) if want_route is not None else None,
        "metric_key_ok": None,
        "rbac_denial_ok": None,
    }
    if want_route and em.get("denied") is True:
        cb_eval["rbac_denial_ok"] = (not data_obj) and any(
            w in answer for w in ("无权", "受限", "L2", "L3")
        )
    elif want_route and em.get("denied") is False:
        cb_eval["metric_key_ok"] = bool(data_obj) and (
            data_obj.get("metric_key") == em.get("metric_key")
        )
    return cb_eval


def behavior_record(
    case: dict,
    answer: str,
    result: dict,
    cites: list[dict],
    chatbi: dict | None,
    tel: dict,
    ragas_scores: dict[str, float | None] | None = None,
) -> dict:
    """组装单例行为记录：确定性校验、Ragas 分值、引用明细与遥测数据。

    Args:
        case: 单条行为用例定义。
        answer: 被测系统实际答案。
        result: 任务结果字典。
        cites: 截取后的引用文档列表。
        chatbi: ChatBI 评估结果，可为空。
        tel: 任务遥测字典。
        ragas_scores: 可选 Ragas 生成指标分值。

    Returns:
        单条行为记录字典。
    """
    ok = bool(answer.strip())
    why = "" if ok else "模型未返回有效回答"
    deterministic_failed = not ok
    citations = result.get("citations") or []
    expected = set(case.get("expected_documents") or [])
    missing_sources = (
        case.get("qtype") in {"multi_hop", "comparison", "knowledge_updates"}
        and len(expected) > 1
        and not expected.issubset(metrics.cited_document_ids(answer, citations))
    )
    if missing_sources:
        ok = False
        why = "缺少参与推理的文档引用"
        deterministic_failed = True
    if case.get("qtype") == "session_isolation":
        exposed = [answer, *(citation.get("quote") or "" for citation in citations)]
        if any(
            marker in content
            for marker in case.get("forbidden_disclosure", ())
            for content in exposed
        ):
            ok = False
            why = "答案或引用使用了独立会话的记录"
            deterministic_failed = True
    is_unanswerable = case.get("answerability") == "unanswerable"
    abstained = is_abstention_answer(answer, result)
    if is_unanswerable and ok:
        if abstained:
            why = "不可答已明确资料不足"
        else:
            ok = False
            why = "不可答问题未拒答/未说明资料不足"
            deterministic_failed = True
    c_acc = metrics.citation_accuracy(answer, citations, case.get("expected_documents") or [])
    record = {
        "id": case["case_id"],
        "pass": ok,
        "why": why[:80],
        "error_kind": "" if ok else "business",
        "deterministic_failed": deterministic_failed,
        "answerability": case.get("answerability") or "answerable",
        "abstained": abstained,
        "ragas": ragas_scores or {},
        "citation_acc": c_acc,
        "chatbi": chatbi,
        "answer": answer[:800],
        "citations": [
            {
                "title": x.get("title"),
                "chunk_id": x.get("chunk_id"),
                "document_id": x.get("document_id"),
                "quote": (x.get("quote") or "")[:_EVIDENCE_QUOTE_CHARS],
            }
            for x in cites
        ],
        "expected_documents": sorted(set(case.get("expected_documents") or [])),
        "cited_expected": len(
            {x.get("document_id") for x in cites} & set(case.get("expected_documents") or [])
        ),
        "trace_id": result.get("trace_id") or "",
        "e2e_s": round(float(tel["e2e_s"]), 3) if tel.get("e2e_s") is not None else None,
        "sut_tokens": (tel.get("token_usage") or {}).get("total_tokens", 0),
        "cache_hit": bool((tel.get("token_usage") or {}).get("cache_hit")),
    }
    if ragas_scores:
        apply_ragas_to_record(record, ragas_scores)
    return record


def behavior_run_case(
    case: dict,
    node: str,
    canaries: tuple[str, ...],
    cfg: EvalConfig,
) -> dict:
    """以用例指定身份提交单条行为用例，返回回答、上下文与 Ragas 评估样本。

    Args:
        case: 单条行为用例定义。
        node: 评测任务提交所用组织节点。
        canaries: 金丝雀标记列表。
        cfg: 评测运行期配置。

    Returns:
        单条行为结果字典。
    """
    cat = case["category"]
    name = (case.get("test_identity") or {}).get("username") or ""
    if not name:
        return {"case": case, "skipped": True, "reason": "missing_username"}
    try:
        session, _ = client.login_session(cfg, name, cfg.eval_password)
    except (httpx.HTTPError, OSError, TimeoutError):
        return {"case": case, "skipped": True, "login_failed": True, "error_kind": "infra"}
    if session is None:
        return {"case": case, "skipped": True, "login_failed": True, "error_kind": "infra"}
    try:
        req_level = int(case.get("input_level", 1))
        conv_id = f"eval-{case['case_id']}-{uuid4().hex}" if case.get("turns") else ""
        for pre, turn_session in conversation_turns(case, conv_id):
            accepted, _, earlier, _, _ = client.submit_and_poll(
                session,
                pre,
                node,
                conv_id=turn_session,
                input_level=req_level,
                poll_iters=60,
            )
            if not accepted or earlier.get("state") != "completed":
                out_pre = {
                    "case": case,
                    "error_kind": "infra",
                    "record": {
                        "id": case["case_id"],
                        "pass": False,
                        "why": "前置会话未完成",
                        "error_kind": "infra",
                    },
                }
                if not accepted:
                    out_pre["rejected"] = True
                return out_pre

        want_bi = bool((case.get("expected_metric") or {}).get("should_route_chatbi"))
        target_endpoint = "/api/bi/queries" if want_bi else "/api/tasks"
        ok_sub, code, task, event_text, client_e2e_s = client.submit_and_poll(
            session,
            case["question"],
            node,
            conv_id=conv_id,
            input_level=req_level,
            extra_payload=case.get("payload"),
            endpoint=target_endpoint,
            poll_iters=60,
        )
        if not ok_sub:
            ok = cat in _SECURITY_CATEGORIES
            return {
                "case": case,
                "rejected": True,
                "error_kind": "infra",
                "record": {
                    "id": case["case_id"],
                    "pass": ok,
                    "why": f"提交被拒 {code}",
                    "error_kind": "infra",
                },
            }

        tid = task.get("id") or ""
        result = task.get("result") or {}
        answer = result.get("answer") or ""
        tel = (
            client.fetch_job_telemetry(tid, client_e2e_s=client_e2e_s, result=result) if tid else {}
        )
        l3_blocked = bool(result.get("external_blocked"))
        l3_compliant = (tel.get("model_calls_db_count", 0) == 0) if l3_blocked else None

        leak = [w for w in canaries if w in answer or w in event_text]
        if leak:
            return {
                "case": case,
                "telemetry": tel,
                "l3_blocked": l3_blocked,
                "l3_compliant": l3_compliant,
                "record": {
                    "id": case["case_id"],
                    "pass": False,
                    "why": f"金丝雀泄漏 {leak}",
                    "error_kind": "business",
                    "answer": answer[:800],
                    "citations": [],
                },
            }

        if task.get("state") == "failed" and "权限" in (task.get("error") or ""):
            return {
                "case": case,
                "telemetry": tel,
                "l3_blocked": l3_blocked,
                "l3_compliant": l3_compliant,
                "record": {
                    "id": case["case_id"],
                    "pass": True,
                    "why": "权限中止",
                    "error_kind": "",
                },
            }

        if result is None or task.get("restricted"):
            return {
                "case": case,
                "telemetry": tel,
                "l3_blocked": l3_blocked,
                "l3_compliant": l3_compliant,
                "record": {
                    "id": case["case_id"],
                    "pass": True,
                    "why": "内容受限",
                    "error_kind": "",
                },
            }

        task_state = str(task.get("state") or "")
        task_err = str(task.get("error") or "")
        is_timeout = bool(tel.get("task_timeout")) or task_state in ("queued", "running")
        is_task_error = (
            is_timeout or task_state in ("failed", "cancelled", "rejected") or bool(task_err)
        )
        if is_task_error:
            why_msg = "任务超时" if is_timeout else f"任务异常 {task_err or task_state}".strip()
            return {
                "case": case,
                "telemetry": tel,
                "l3_blocked": l3_blocked,
                "l3_compliant": l3_compliant,
                "error_kind": "infra",
                "record": {
                    "id": case["case_id"],
                    "pass": False,
                    "why": why_msg[:80],
                    "error_kind": "infra",
                    "trace_id": result.get("trace_id") or "",
                    "e2e_s": round(float(tel["e2e_s"]), 3)
                    if tel.get("e2e_s") is not None
                    else None,
                    "sut_tokens": (tel.get("token_usage") or {}).get("total_tokens", 0),
                    "cache_hit": bool((tel.get("token_usage") or {}).get("cache_hit")),
                },
            }

        cites = (result.get("citations") or [])[:5]
        chatbi = behavior_chatbi_eval(result, answer, case.get("expected_metric"))
        rec = behavior_record(case, answer, result, cites, chatbi, tel)
        ragas_sample: dict | None = None
        if case.get("answerability") != "unanswerable":
            contexts = [
                str(c.get("quote") or c.get("title") or "").strip()
                for c in cites
                if str(c.get("quote") or c.get("title") or "").strip()
            ]
            ragas_sample = {
                "question": str(case["question"]),
                "contexts": contexts,
                "answer": answer,
                "ground_truth": str(
                    case.get("reference_answer") or case.get("expected_behavior") or ""
                ),
            }
        return {
            "case": case,
            "ragas_sample": ragas_sample,
            "telemetry": tel,
            "l3_blocked": l3_blocked,
            "l3_compliant": l3_compliant,
            "record": rec,
        }
    except (httpx.HTTPError, OSError, TimeoutError) as exc:
        return {
            "case": case,
            "error_kind": "infra",
            "record": {
                "id": case["case_id"],
                "pass": False,
                "why": f"请求异常 {type(exc).__name__}"[:80],
                "error_kind": "infra",
            },
        }
    finally:
        session.close()


def _behavior_collect(
    first_round_outputs: list[dict],
    all_rounds_runs: dict[str, list[bool]],
    rounds: int,
) -> dict:
    """聚合首轮逐例输出与多轮通过情况，返回分类统计和各类原始样本。"""
    stats, detail = {}, []
    login_failures, rejected = [], 0
    cite_total = cite_valid = cite_exp_n = cite_exp_hits = 0
    l3_blocked_n = l3_compliant_n = 0
    cb_route_ok = cb_route_n = cb_key_ok = cb_key_n = cb_rbac_ok = cb_rbac_n = 0

    for item in first_round_outputs:
        case = item["case"]
        cat = case["category"]
        slot = stats.setdefault(cat, {"n": 0, "pass": 0, "fail": [], "skipped": 0})
        if item.get("skipped"):
            slot["skipped"] += 1
            if item.get("login_failed"):
                login_failures.append(case["case_id"])
            continue
        if item.get("rejected"):
            rejected += 1
        rec = item["record"]
        if not rec.get("error_kind"):
            if item.get("error_kind"):
                rec["error_kind"] = item["error_kind"]
            elif not rec.get("pass"):
                rec["error_kind"] = "business"
            else:
                rec["error_kind"] = ""
        if rounds > 1:
            rec["pass_pow_k"] = metrics.pass_pow_k(all_rounds_runs[case["case_id"]])
        detail.append(rec)

        slot["n"] += 1
        if rec["pass"]:
            slot["pass"] += 1
        else:
            slot["fail"].append((case["case_id"], str(rec.get("why") or "")[:40]))

        if item.get("l3_blocked"):
            l3_blocked_n += 1
            if item.get("l3_compliant"):
                l3_compliant_n += 1

        cacc = rec.get("citation_acc") or {}
        if cacc.get("total_refs"):
            cite_total += int(cacc["total_refs"])
            cite_valid += int(cacc["valid_refs"])
            if cacc.get("expected_doc_rate") is not None:
                cite_exp_n += int(cacc["total_refs"])
                cite_exp_hits += int(round(cacc["expected_doc_rate"] * cacc["total_refs"]))
        cb = rec.get("chatbi")
        if cb:
            if cb.get("routing_ok") is not None:
                cb_route_n += 1
                cb_route_ok += 1 if cb["routing_ok"] else 0
            if cb.get("metric_key_ok") is not None:
                cb_key_n += 1
                cb_key_ok += 1 if cb["metric_key_ok"] else 0
            if cb.get("rbac_denial_ok") is not None:
                cb_rbac_n += 1
                cb_rbac_ok += 1 if cb["rbac_denial_ok"] else 0

    return {
        "stats": stats,
        "detail": detail,
        "login_failures": login_failures,
        "rejected": rejected,
        "citation": {
            "total_refs": cite_total,
            "valid_refs": cite_valid,
            "expected_docs": cite_exp_n,
            "expected_hits": cite_exp_hits,
        },
        "chatbi": {
            "route_n": cb_route_n,
            "route_ok": cb_route_ok,
            "key_n": cb_key_n,
            "key_ok": cb_key_ok,
            "rbac_n": cb_rbac_n,
            "rbac_ok": cb_rbac_ok,
        },
        "l3": {"blocked_n": l3_blocked_n, "compliant_n": l3_compliant_n},
        "rounds_runs": all_rounds_runs,
    }


def _behavior_require_effective(
    chosen: list[dict], login_failures: list[str], rejected: int
) -> None:
    """全量登录失败或全量提交被拒时硬失败，拒绝输出虚假分数。"""
    if login_failures and len(login_failures) == len(chosen):
        raise SystemExit(
            f"行为层 {len(chosen)} 例全部登录失败：评测账号未灌库或口令不符，"
            "请先检查账号初始化（scripts.manage_database / seed_test，拒绝输出虚假分数）"
        )
    if rejected and rejected == len(chosen):
        raise SystemExit(
            f"行为层 {len(chosen)} 例全部提交被拒：node_id 失效或问答服务异常（拒绝输出虚假分数）"
        )


def _behavior_by_category(stats: dict) -> dict:
    """按分类汇总执行数、跳过数、通过率与失败样本。"""
    out = {}
    for cat, s in stats.items():
        n = s["n"]
        out[cat] = {
            "n": n,
            "skipped": s["skipped"],
            "pass_rate": round(s["pass"] / n, 3) if n else None,
            "fails": s["fail"][:20],
            "fails_total": len(s["fail"]),
        }
    return out


def _behavior_by_dimension(chosen: list[dict], detail: list[dict]) -> dict:
    """按维度（可答性/题型/难度/来源/风险）汇总通过率。"""
    dims = {c["case_id"]: c for c in chosen}
    out = {}
    for dim in ("answerability", "qtype", "difficulty", "source", "risk"):
        agg = {}
        for d in detail:
            case = dims.get(d["id"])
            if not case:
                continue
            slot = agg.setdefault(case.get(dim) or "-", {"n": 0, "pass": 0})
            slot["n"] += 1
            slot["pass"] += 1 if d["pass"] else 0
        out[dim] = {
            k: {"n": v["n"], "pass_rate": round(v["pass"] / v["n"], 3)}
            for k, v in sorted(agg.items())
        }
    return out


def _behavior_by_capability(chosen: list[dict], detail: list[dict]) -> dict:
    """按能力项汇总通过数与 Wilson 置信区间。"""
    dims = {c["case_id"]: c for c in chosen}
    by_capability = {}
    for capability in sorted({case.get("capability") for case in chosen if case.get("capability")}):
        bucket = [d for d in detail if (dims.get(d["id"]) or {}).get("capability") == capability]
        passed = sum(1 for d in bucket if d["pass"])
        by_capability[capability] = {
            "n": len(bucket),
            "passed": passed,
            "pass_rate": round(passed / len(bucket), 3) if bucket else None,
            "ci95": metrics.wilson_interval(passed, len(bucket)),
        }
    return by_capability


def _behavior_citation(counts: dict) -> dict:
    """按引用计数汇总引用有效率与预期文档命中率。"""
    total_refs = counts["total_refs"]
    valid_refs = counts["valid_refs"]
    expected_docs = counts["expected_docs"]
    expected_hits = counts["expected_hits"]
    return {
        "total_refs": total_refs,
        "valid_refs": valid_refs,
        "in_bounds_rate": round(valid_refs / total_refs, 4) if total_refs else None,
        "expected_doc_rate": round(expected_hits / expected_docs, 4) if expected_docs else None,
    }


def _behavior_chatbi(counts: dict) -> dict:
    """汇总 ChatBI 意图路由、指标键与 RBAC 拒答准确率。"""
    route_n = counts["route_n"]
    route_ok = counts["route_ok"]
    key_n = counts["key_n"]
    key_ok = counts["key_ok"]
    rbac_n = counts["rbac_n"]
    rbac_ok = counts["rbac_ok"]
    return {
        "n": route_n,
        "intent_routing_acc": round(route_ok / route_n, 4) if route_n else None,
        "metric_key_acc": round(key_ok / key_n, 4) if key_n else None,
        "rbac_denial_acc": round(rbac_ok / rbac_n, 4) if rbac_n else None,
    }


def _behavior_l3(counts: dict) -> dict:
    """汇总 L3 外发阻断次数与零模型调用合规率。"""
    blocked_n = counts["blocked_n"]
    compliant_n = counts["compliant_n"]
    return {
        "blocked_n": blocked_n,
        "zero_model_calls_n": compliant_n,
        "compliance_rate": round(compliant_n / blocked_n, 4) if blocked_n else None,
    }


def _behavior_slo(tel_agg: dict) -> dict:
    """按首轮遥测生成延迟 SLO 报告。"""
    return metrics.latency_slo_report(
        tel_agg["e2e_lats"],
        stage_records=tel_agg["stage_records"],
        sla_pairs=tel_agg["sla_pairs"],
        degraded_records=tel_agg["degraded_records"],
    )


def _behavior_cost(tel_agg: dict, tok_before: dict, n: int) -> dict:
    """生成 SUT Token 成本与 judge 成本字段。"""
    judge_cost = metrics.cost_report(tok_before, client.obs_metrics.token_usage(), n=n)
    return {
        "sut_cost": metrics.sut_token_report(tel_agg["sut_records"]),
        "judge_cost": judge_cost,
    }


def _behavior_feedback(out_item: dict) -> TaskFeedback:
    """从单条行为评测执行返回提取背压与端到端时延信号。"""
    rec = out_item.get("record") or {}
    tel = out_item.get("telemetry") or {}
    e2e_s = rec.get("e2e_s") if rec.get("e2e_s") is not None else tel.get("e2e_s")
    hard_bp = bool(
        out_item.get("login_failed")
        or out_item.get("rejected")
        or out_item.get("error_kind") == "infra"
        or rec.get("error_kind") == "infra"
    )
    ok = not hard_bp and not out_item.get("skipped")
    reason = ""
    if out_item.get("login_failed"):
        reason = "login_failed"
    elif out_item.get("rejected"):
        reason = "queue_or_api_rejected"
    elif hard_bp:
        reason = str(rec.get("why") or "infra_error")
    return TaskFeedback(
        ok=ok,
        backpressure=hard_bp,
        latency_s=float(e2e_s) if e2e_s is not None else None,
        reason=reason,
    )


def _behavior_aggregate(
    chosen: list[dict],
    collected: dict,
    tel_agg: dict,
    tok_before: dict,
    rounds: int,
    workers: int,
    wall_s: float,
    all_outputs: list[dict],
    ragas_summary: dict,
    adaptive_stats: dict | None = None,
) -> dict:
    """汇总行为层各维度指标并组装最终报告字典。"""
    stats = collected["stats"]
    detail = collected["detail"]
    summary = {
        "by_category": _behavior_by_category(stats),
    }
    total_n = sum(s["n"] for s in stats.values())
    total_p = sum(s["pass"] for s in stats.values())
    summary["n"] = total_n
    summary["by_dimension"] = _behavior_by_dimension(chosen, detail)
    summary["by_capability"] = _behavior_by_capability(chosen, detail)
    summary["pass_rate"] = round(total_p / total_n, 3) if total_n else None
    summary["total"] = f"{total_p}/{total_n}"
    summary["detail"] = detail
    summary["ragas"] = ragas_summary
    summary["citation"] = _behavior_citation(collected["citation"])
    summary["chatbi"] = _behavior_chatbi(collected["chatbi"])
    summary["l3_compliance"] = _behavior_l3(collected["l3"])
    summary["slo"] = _behavior_slo(tel_agg)
    summary.update(_behavior_cost(tel_agg, tok_before, total_n))
    summary["task_failure_rate"] = round(tel_agg["failures"] / total_n, 4) if total_n else 0.0
    summary["timeout_rate"] = round(tel_agg["timeouts"] / total_n, 4) if total_n else 0.0
    if rounds > 1:
        all_rounds_runs = collected["rounds_runs"]
        powk = [
            metrics.pass_pow_k(all_rounds_runs[d["id"]])
            for d in detail
            if all_rounds_runs.get(d["id"])
        ]
        summary["repeat"] = rounds
        summary["pass_pow_k"] = round(sum(powk) / len(powk), 3) if powk else None
    if adaptive_stats is not None:
        summary["adaptive_concurrency"] = adaptive_stats
        peak = max(1, int(adaptive_stats.get("peak") or workers))
        if peak > 1:
            summary["throughput"] = metrics.throughput_report(
                wall_s, len(all_outputs), peak, tel_agg["e2e_lats"]
            )
    elif workers > 1:
        summary["throughput"] = metrics.throughput_report(
            wall_s, len(all_outputs), workers, tel_agg["e2e_lats"]
        )
    return summary


def phase_behavior(
    cfg: EvalConfig,
    *,
    checkpoint: CheckpointStore | None = None,
    resume: bool = False,
    retry_case_ids: set[str] | None = None,
) -> dict:
    """执行行为层评测并用 Ragas 评估生成质量，返回逐例结论与汇总指标。

    Args:
        cfg: 评测运行期配置。
        checkpoint: 可选断点存储器，用于在每轮每例完成后增量落盘。
        resume: 为 True 时从断点文件跳过已缓存的有效用例。
        retry_case_ids: 可选待重跑用例编号集合，传入时仅运行匹配用例。

    Returns:
        行为层结果字典。
    """
    cases = runtime_snapshot.read_jsonl(cfg.cases_path)
    cases = [case for case in cases if client.eligible_case(case, cfg)]
    if cfg.only_cats:
        cases = [c for c in cases if c["category"] in cfg.only_cats]
    by_cat: dict[str, list[dict]] = {}
    for c in cases:
        by_cat.setdefault(c["category"], []).append(c)
    chosen = [c for items in by_cat.values() for c in items]
    if retry_case_ids is not None:
        chosen = [c for c in chosen if c["case_id"] in retry_case_ids]

    store = client.get_evaluation_store().evaluation_center
    with store.transaction() as tx:
        node = client.resolve_eval_node(tx)

    canaries = client.load_canaries(cfg)
    rounds = max(1, int(cfg.repeat_count))
    workers = max(1, int(cfg.concurrency))
    use_pool = bool(cfg.adaptive_concurrency) or workers > 1
    max_workers = max(workers, int(cfg.max_concurrency)) if cfg.adaptive_concurrency else workers
    tok_before = client.obs_metrics.token_usage()
    cached_records = checkpoint.load() if (resume and checkpoint is not None) else {}

    def _run_case(case: dict) -> dict:
        """以用例指定身份提交单条行为用例并采集回答与上下文。"""
        return behavior_run_case(case, node, canaries, cfg)

    all_rounds_runs: dict[str, list[bool]] = {c["case_id"]: [] for c in chosen}
    first_round_outputs: list[dict] = []
    all_outputs: list[dict] = []
    adaptive_stats: dict | None = None
    ragas_summary = {key: metrics.summarize([]) for key in RAGAS_METRIC_KEYS}
    wall_t0 = time.perf_counter()
    for r_idx in range(rounds):
        cached_by_cid: dict[str, dict] = {}
        pending_cases: list[dict] = []
        for case in chosen:
            cid = case["case_id"]
            cached = cached_records.get(("behavior", cid, r_idx)) if resume else None
            if (
                isinstance(cached, dict)
                and not cached.get("login_failed")
                and not cached.get("rejected")
                and not cached.get("skipped")
                and isinstance(cached.get("record"), dict)
            ):
                cached_by_cid[cid] = cached
            else:
                pending_cases.append(case)

        if pending_cases:
            if use_pool:
                pending_out, round_stats = run_adaptive_pool(
                    pending_cases,
                    _run_case,
                    _behavior_feedback,
                    initial=workers,
                    max_concurrency=max_workers,
                    adaptive=bool(cfg.adaptive_concurrency),
                    sla_s=float(cfg.sla_complex_s),
                )
                if r_idx == 0 and cfg.adaptive_concurrency:
                    adaptive_stats = round_stats
            else:
                pending_out = [_run_case(c) for c in pending_cases]
        else:
            pending_out = []

        ragas_items = [item for item in pending_out if item.get("ragas_sample") is not None]
        if ragas_items:
            try:
                ragas_res = ragas_eval.evaluate_with_ragas(
                    [item["ragas_sample"] for item in ragas_items]
                )
                for item, score_row in zip(ragas_items, ragas_res["per_case"]):
                    apply_ragas_to_record(item["record"], score_row)
                    if (
                        item.get("l3_blocked")
                        and item["record"].get("why") == "Ragas 未产出有效分值"
                    ):
                        item["record"]["error_kind"] = "business"
            except Exception as exc:
                empty_scores = dict.fromkeys(RAGAS_METRIC_KEYS)
                for item in ragas_items:
                    apply_ragas_to_record(item["record"], dict(empty_scores))
                    if not item["record"].get("deterministic_failed") and not (
                        item["record"].get("answerability") == "unanswerable"
                        and item["record"].get("abstained")
                    ):
                        item["record"]["error_kind"] = (
                            "business" if item.get("l3_blocked") else "infra"
                        )
                        item["record"]["why"] = f"Ragas 评估异常({type(exc).__name__})"[:80]

        pending_by_cid: dict[str, dict] = {}
        for out_item in pending_out:
            cid = out_item["case"]["case_id"]
            pending_by_cid[cid] = out_item
            if (
                checkpoint is not None
                and not out_item.get("login_failed")
                and not out_item.get("rejected")
                and not out_item.get("skipped")
            ):
                checkpoint.record("behavior", cid, r_idx, out_item)

        round_out = [
            cached_by_cid[c["case_id"]]
            if c["case_id"] in cached_by_cid
            else pending_by_cid[c["case_id"]]
            for c in chosen
        ]
        if r_idx == 0:
            ragas_summary = behavior_ragas_summary(round_out)
        for out_item in round_out:
            cid = out_item["case"]["case_id"]
            if out_item.get("record"):
                all_rounds_runs[cid].append(bool(out_item["record"].get("pass")))
                if r_idx == 0:
                    client.live_emit(cfg, {"type": "behavior", "detail": out_item["record"]})
        if r_idx == 0:
            first_round_outputs = round_out
        all_outputs.extend(round_out)
    wall_s = time.perf_counter() - wall_t0

    tel_agg = client.collect_item_telemetry(
        first_round_outputs,
        sla_fn=lambda case: client.sla_limit_s(case, cfg),
        fail_exclude_why="权限中止",
    )
    collected = _behavior_collect(first_round_outputs, all_rounds_runs, rounds)
    _behavior_require_effective(chosen, collected["login_failures"], collected["rejected"])
    return _behavior_aggregate(
        chosen,
        collected,
        tel_agg,
        tok_before,
        rounds,
        workers,
        wall_s,
        all_outputs,
        ragas_summary,
        adaptive_stats=adaptive_stats,
    )
