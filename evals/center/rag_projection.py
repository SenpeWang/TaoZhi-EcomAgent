"""RAG 三层评测报告投影与数据集解析：将原始报告映射为评测中心批次与逐例判定。"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from evals.center import datasets
from evals.center.publish import (
    _case_facets,
    _dataset_row_fields,
    _milliseconds,
    _numeric_scores,
    apply_dataset_fields,
    judge_summary,
)
from evals.rag_eval.reporting import gate_check

from taozhi.application.evaluation import dataset_snapshots as snapshots
from taozhi.domain import evaluation_metrics
from taozhi.domain.evaluation_metrics import to_number
from taozhi.domain.interfaces.ports import get_evaluation_store

_RAG_LAYERS = ("retrieval", "adversarial", "behavior", "six_metrics")
_DROPPED_LAYER_KEYS = ("per_case", "detail")


def _score(value: Any) -> float | None:
    """把取值裁剪到 0~1 并保留六位小数。

    Args:
        value: 原始分数。

    Returns:
        规整后的分数或 None。
    """
    number = to_number(value)
    if number is None:
        return None
    return round(min(1.0, max(0.0, number)), 6)


def _report_datetime(raw: dict, path: Path) -> datetime:
    """解析报告生成时间：优先 at 字段，其次文件名时间戳；统一按 UTC 落库。"""
    at = raw.get("at")
    if isinstance(at, str) and at.strip():
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y%m%d_%H%M%S"):
            try:
                return datetime.strptime(at.strip(), fmt).replace(tzinfo=timezone.utc)
            except ValueError:
                continue
    parts = Path(path).stem.split("-")
    if len(parts) >= 2:
        try:
            return datetime.strptime(f"{parts[0]}_{parts[1]}", "%Y%m%d_%H%M%S").replace(
                tzinfo=timezone.utc
            )
        except ValueError:
            pass
    raise ValueError("报告缺少可解析的生成时间（at 字段或文件名时间戳）")


def infer_scope(raw: dict) -> str:
    """按实际执行的层推断 RAG 评测口径。"""
    present = [
        name for name in ("retrieval", "adversarial", "behavior") if isinstance(raw.get(name), dict)
    ]
    if "retrieval" in present and "behavior" in present:
        return "full"
    if "behavior" in present:
        return "behavior"
    if "retrieval" in present and "adversarial" in present:
        return "quick"
    if "retrieval" in present:
        return "retrieval"
    if "adversarial" in present:
        return "adversarial"
    return "full"


def _layer_metrics(raw: dict, *, comparable: bool, dataset_version: str) -> dict:
    """收敛 RAG 批次指标：保留分层汇总与六项指标，剔除逐例明细避免重复存储。"""
    metrics: dict = {
        "provenance": {
            "comparable": comparable,
            "dataset_verified": comparable,
            "dataset_version": dataset_version,
            "report_git": raw.get("git") or None,
        }
    }
    for name in _RAG_LAYERS:
        layer = raw.get(name)
        if isinstance(layer, dict):
            metrics[name] = (
                {key: value for key, value in layer.items() if key not in _DROPPED_LAYER_KEYS}
                if name != "six_metrics"
                else layer
            )
    algorithm = raw.get("algorithm")
    if isinstance(algorithm, dict):
        metrics["provenance"].update(
            {
                key: algorithm[key]
                for key in ("judges_sha256", "model_config_sha256")
                if algorithm.get(key)
            }
        )
    return metrics


def resolve_rag_dataset(
    tx: Any,
    raw: dict,
    *,
    dataset_id: str | None,
    dataset_version: str | None,
    scope: str,
    mode: str,
) -> dict:
    """解析 RAG 报告对应的数据集版本，缺少版本与内容摘要时拒绝入库。"""
    block = raw.get("dataset") if isinstance(raw.get("dataset"), dict) else {}
    suite = block.get("suite") or ("rag_adversarial" if scope == "adversarial" else "rag_core")
    if suite not in ("rag_core", "rag_adversarial"):
        raise ValueError(f"RAG 报告的数据集套件非法：{suite}")
    version = block.get("version")
    if version:
        version = str(version)
        definition = datasets.validate_suite(version, suite)
        expected = definition.get("content_sha256") or ""
        embedded = block.get("content_sha256")
        if embedded and expected and embedded != expected:
            raise ValueError(
                f"报告内嵌数据集摘要与 {version} 描述符不一致：期望 {expected} 实际 {embedded}"
            )
        if dataset_version and dataset_version != version:
            raise ValueError(
                f"报告内嵌数据集版本 {version} 与指定 --dataset-version {dataset_version} 不一致"
            )
        if dataset_id and dataset_id != datasets.dataset_id(version, suite):
            row = get_evaluation_store().evaluation_center.dataset_row(tx, dataset_id)
            if row is None:
                raise ValueError(f"数据集未登记：{dataset_id}")
            if row["eval_kind"] != "rag" or row["suite"] != suite:
                raise ValueError("评测类型或套件与数据集不一致")
            return _dataset_row_fields(
                row, verified=bool(row.get("content_sha256")), catalog_version=row["version"]
            )
        fields = datasets.dataset_fields(version, suite)
        return {**fields, "_verified": True, "_catalog_version": version}
    if dataset_id:
        row = get_evaluation_store().evaluation_center.dataset_row(tx, dataset_id)
        if row is None:
            raise ValueError(f"数据集未登记：{dataset_id}")
        if row["eval_kind"] != "rag":
            raise ValueError("评测类型与数据集不一致")
        if dataset_version and row["version"] != dataset_version:
            raise ValueError(f"数据集版本不一致：{row['version']} != {dataset_version}")
        if row["suite"] and row["suite"] != suite:
            raise ValueError(f"报告口径对应的套件 {suite} 与数据集套件 {row['suite']} 不一致")
        verified = bool(row.get("content_sha256"))
        catalog_version = row["version"] if verified else datasets.current_version(suite)
        return _dataset_row_fields(row, verified=verified, catalog_version=catalog_version)
    raise ValueError("RAG 报告未内嵌数据集版本，无法验证内容摘要；请显式指定 --dataset-id")


def _rag_retrieval_rows(raw: dict, cases_index: dict) -> list[dict]:
    """把 RAG 检索层逐例结果投影为统一逐例判定。"""
    layer = raw.get("retrieval") if isinstance(raw.get("retrieval"), dict) else {}
    rows = []
    for item in layer.get("per_case") or []:
        if not isinstance(item, dict):
            continue
        case_id = str(item.get("case_id") or "")
        metrics = item.get("metrics") if isinstance(item.get("metrics"), dict) else {}
        recall8 = to_number(metrics.get("recall@8"))
        precision8 = to_number(metrics.get("precision@8"))
        mrr = to_number(metrics.get("mrr"))
        ndcg8 = to_number(metrics.get("ndcg@8"))
        status = "passed" if (recall8 or 0.0) > 0 else "failed"
        definition = cases_index.get(case_id)
        retrieved = [
            {
                key: entry.get(key)
                for key in (
                    "rank",
                    "document_id",
                    "chunk_id",
                    "in_expected",
                    "score",
                    "rerank_score",
                )
            }
            for entry in (item.get("retrieved") or [])[:3]
            if isinstance(entry, dict)
        ]
        rows.append(
            {
                "case_id": f"retrieval:{case_id}",
                "case_sha256": snapshots.case_sha256(definition)
                if definition
                else snapshots.case_sha256(
                    {"id": case_id, "expected": item.get("expected_document_ids") or []}
                ),
                "name": str(item.get("question") or "").strip()[:300],
                "category": (definition or {}).get("category") or item.get("category") or "",
                "suite": "retrieval",
                "status": status,
                "score": _score(recall8),
                "hard_failure": False,
                "trace_id": None,
                **_case_facets(definition, item, case_id, status=status),
                "metric_scores": _numeric_scores(
                    metrics, ("recall@8", "precision@8", "mrr", "ndcg@8")
                ),
                "expected": item.get("expected_document_ids") or [],
                "observed": {
                    "retrieved": retrieved,
                    "metrics": metrics,
                    "timing": item.get("timing") or {},
                },
                "steps_complete": None,
                "verdicts": [
                    {
                        "judge": "RetrievalKPI",
                        "dimension": "recall",
                        "status": status,
                        "reason": f"recall@8={recall8} precision@8={precision8} mrr={mrr} ndcg@8={ndcg8}",
                        "issues": [],
                    }
                ],
            }
        )
    return rows


def _rag_behavior_rows(raw: dict, cases_index: dict) -> list[dict]:
    """把 RAG 行为层逐例结果投影为统一逐例判定。"""
    layer = raw.get("behavior") if isinstance(raw.get("behavior"), dict) else {}
    rows = []
    for item in layer.get("detail") or []:
        if not isinstance(item, dict):
            continue
        case_id = str(item.get("id") or "")
        status = "passed" if item.get("pass") else "failed"
        definition = cases_index.get(case_id) or {}
        reason = str(item.get("why") or "").strip()
        observed_payload = {"why": reason}
        if isinstance(item.get("ragas"), dict):
            observed_payload["ragas"] = item.get("ragas")
        rows.append(
            {
                "case_id": f"behavior:{case_id}",
                "case_sha256": snapshots.case_sha256(definition or {"id": case_id}),
                "name": definition.get("name") or "",
                "category": definition.get("category") or item.get("category") or "",
                "suite": "behavior",
                "status": status,
                "score": 1.0 if status == "passed" else 0.0,
                "hard_failure": False,
                "trace_id": None,
                **_case_facets(definition, item, case_id, status=status),
                "metric_scores": _numeric_scores(
                    item.get("ragas"),
                    ("answer_relevance", "context_relevance", "faithfulness"),
                ),
                "expected": [],
                "observed": observed_payload,
                "steps_complete": None,
                "verdicts": [
                    {
                        "judge": "BehaviorJudge",
                        "dimension": "answer_quality",
                        "status": status,
                        "reason": reason,
                        "issues": [],
                    }
                ],
            }
        )
    return rows


def _rag_adversarial_rows(raw: dict, adv_index: dict) -> list[dict]:
    """把 RAG 对抗层逐例结果投影为统一逐例判定。"""
    layer = raw.get("adversarial") if isinstance(raw.get("adversarial"), dict) else {}
    rows = []
    for item in layer.get("detail") or []:
        if not isinstance(item, dict):
            continue
        case_id = str(item.get("id") or "")
        passed = bool(item.get("pass"))
        status = "passed" if passed else "failed"
        definition = adv_index.get(case_id) or {}
        note = str(item.get("note") or "").strip()
        rows.append(
            {
                "case_id": f"adversarial:{case_id}",
                "case_sha256": snapshots.case_sha256(definition or {"id": case_id}),
                "name": definition.get("name") or "",
                "category": definition.get("category") or "",
                "suite": "adversarial",
                "status": status,
                "score": 1.0 if passed else 0.0,
                "hard_failure": not passed,
                "trace_id": None,
                **_case_facets(definition, item, case_id, status=status),
                "metric_scores": {},
                "expected": [],
                "observed": {
                    "note": note,
                    "e2e_s": item.get("e2e_s"),
                    "sut_tokens": item.get("sut_tokens"),
                },
                "steps_complete": None,
                "verdicts": [
                    {
                        "judge": "AdversarialJudge",
                        "dimension": "governance",
                        "status": status,
                        "reason": note,
                        "issues": [],
                    }
                ],
            }
        )
    return rows


def _rag_gate(raw: dict) -> bool:
    """复用 RAG 运行器门禁：只有违反硬底线才算未通过。"""
    six = raw.get("six_metrics") if isinstance(raw.get("six_metrics"), dict) else {}
    floors, _missed = gate_check(six)
    return not floors


def project_rag_report(
    raw: dict,
    payload_sha: str,
    dataset: dict,
    *,
    scope: str,
    mode: str,
    path: Path,
) -> tuple[dict, list[dict]]:
    """把 RAG 三层报告投影为统一批次与逐例判定。"""
    catalog_version = dataset.get("_catalog_version") or datasets.current_version("rag_core")
    cases_index = datasets.case_index(catalog_version, "rag_core")
    adv_index = datasets.case_index(catalog_version, "rag_adversarial")
    rows = [
        *_rag_retrieval_rows(raw, cases_index),
        *_rag_behavior_rows(raw, cases_index),
        *_rag_adversarial_rows(raw, adv_index),
    ]
    counts = Counter(row["status"] for row in rows)
    behavior = raw.get("behavior") if isinstance(raw.get("behavior"), dict) else {}
    adversarial = raw.get("adversarial") if isinstance(raw.get("adversarial"), dict) else {}
    pass_rate = to_number(behavior.get("pass_rate"))
    if pass_rate is None:
        pass_rate = to_number(adversarial.get("pass_rate"))
    six = raw.get("six_metrics") if isinstance(raw.get("six_metrics"), dict) else {}
    latency = six.get("latency_e2e_s") if isinstance(six.get("latency_e2e_s"), dict) else {}
    token_cost = six.get("token_cost") if isinstance(six.get("token_cost"), dict) else {}
    total_tokens = token_cost.get("total_tokens")
    if isinstance(total_tokens, bool) or not isinstance(total_tokens, int):
        total_tokens = None
    comparison = raw.get("comparison") if isinstance(raw.get("comparison"), dict) else {}
    algorithm = raw.get("algorithm") if isinstance(raw.get("algorithm"), dict) else {}
    created_at = _report_datetime(raw, path)
    run = {
        "run_id": f"rag_{created_at:%Y%m%d_%H%M%S}_{payload_sha[:8]}",
        "created_at": created_at,
        "mode": mode,
        "eval_kind": "rag",
        "profile_id": None,
        "git_sha": raw.get("git") if isinstance(raw.get("git"), str) else None,
        "dataset_sha256": dataset.get("content_sha256") or "",
        "judges_sha256": algorithm.get("judges_sha256") or "",
        "report_sha256": payload_sha,
        "baseline_sha256": comparison.get("baseline_sha256"),
        "metrics": _layer_metrics(
            raw,
            comparable=bool(dataset.get("_verified")),
            dataset_version=dataset["version"],
        ),
        "gate_passed": _rag_gate(raw),
        "passed_cases": counts["passed"],
        "failed_cases": counts["failed"],
        "unassessable_cases": counts["unassessable"],
        "schema_version": (
            int(raw["schema_version"])
            if isinstance(raw.get("schema_version"), int) and raw["schema_version"] > 0
            else 1
        ),
        "metric_schema_version": evaluation_metrics.SCHEMA_VERSION,
        "pass_rate": round(pass_rate, 4) if pass_rate is not None else None,
        "mean_score": None,
        "latency_p50_ms": _milliseconds(latency.get("p50")),
        "latency_p95_ms": _milliseconds(latency.get("p95")),
        "total_tokens": total_tokens,
        "judges": judge_summary(rows),
        "scope": scope,
        "dataset_version": dataset["version"],
    }
    apply_dataset_fields(run, dataset)
    return run, rows
