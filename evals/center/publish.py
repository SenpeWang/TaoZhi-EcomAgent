"""评测中心唯一入库编排：报告校验 → 批次/逐例落库 → 原始报告 → 审计与基线。

Agent 报告沿用 `evals.agent_eval.publish` 的投影口径；RAG 报告按三层指标投影。
所有写入在调用方事务内完成，重复入库只返回 created=false 且不产生副作用。
"""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
from typing import Any

from evals.center import baselines, datasets, profiles

from taozhi.application.evaluation import dataset_snapshots as snapshots
from taozhi.config import DEFAULT_OWNER_USERNAME, DEFAULT_TENANT_CODE
from taozhi.domain import evaluation_metrics
from taozhi.domain.evaluation_metrics import to_number
from taozhi.domain.evaluation_modes import REAL_EVAL_MODES
from taozhi.domain.interfaces.ports import get_evaluation_store

AGENT_DATASET = "agent_research"
SCOPE_VALUES = ("full", "quick", "retrieval", "adversarial", "behavior")
MODE_VALUES = ("live",)


def resolve_owner(
    tenant_code: str = DEFAULT_TENANT_CODE, owner_username: str = DEFAULT_OWNER_USERNAME
) -> tuple[str, str]:
    """按租户编码与账号登录名解析入库归属。

    Args:
        tenant_code: 企业租户编码。
        owner_username: 批次发起人的登录名。

    Returns:
        (租户编号, 账号编号)。

    Raises:
        ValueError: 租户或账号不存在时抛出。
    """
    store = get_evaluation_store().evaluation_center
    with store.transaction() as tx:
        tenant = store.find_tenant_by_code(tx, tenant_code)
        if tenant is None:
            raise ValueError(f"租户编码不存在：{tenant_code}")
        user = store.find_user_by_username(tx, tenant["id"], owner_username)
        if user is None:
            raise ValueError(f"账号不存在：{owner_username}")
    return tenant["id"], user["id"]


def detect_kind(raw: dict, kind: str = "auto") -> str:
    """识别报告类型：agent 报告带 schema/run_id/case_results，其余按 RAG 三层报告处理。"""
    if kind in ("agent", "rag"):
        return kind
    if kind != "auto":
        raise ValueError(f"未知的报告类型：{kind}")
    if not isinstance(raw, dict):
        raise ValueError("报告内容必须是 JSON 对象")
    schema = raw.get("schema_version")
    if isinstance(schema, int) and (raw.get("run_id") or raw.get("case_results") is not None):
        return "agent"
    if raw.get("case_results") is not None:
        return "agent"
    if any(name in raw for name in ("six_metrics", "retrieval", "adversarial", "behavior")):
        return "rag"
    raise ValueError("无法识别评测报告类型（既非 Agent schema 报告也非 RAG 三层报告）")


def _milliseconds(seconds: Any) -> int | None:
    """把秒级时延换算为毫秒整数。

    Args:
        seconds: 秒级时延。

    Returns:
        毫秒整数或 None。
    """
    number = to_number(seconds)
    return None if number is None else int(round(number * 1000))


def judge_summary(rows: list[dict]) -> list[dict]:
    """按判定器与维度汇总逐例结论，作为批次级指标入库。"""
    buckets: dict[tuple[str, str], dict] = {}
    for row in rows:
        for verdict in row["verdicts"]:
            key = (verdict["judge"], verdict["dimension"])
            bucket = buckets.setdefault(
                key,
                {
                    "judge": verdict["judge"],
                    "dimension": verdict["dimension"],
                    "passed": 0,
                    "failed": 0,
                    "unassessable": 0,
                },
            )
            bucket[verdict["status"]] += 1
    return [buckets[key] for key in sorted(buckets)]


def _dataset_row_fields(row: dict, *, verified: bool, catalog_version: str) -> dict:
    """把数据集登记行转换为入库字段，并标注可比性与用例索引版本。"""
    return {
        "dataset_id": row["dataset_id"],
        "name": row["name"],
        "eval_kind": row["eval_kind"],
        "version": row["version"],
        "description": row.get("description") or "",
        "source": row.get("source") or "live",
        "suite": row.get("suite") or "",
        "status": row.get("status") or "frozen",
        "source_corpus_sha256": row.get("source_corpus_sha256") or "",
        "content_sha256": row.get("content_sha256") or "",
        "case_count": int(row.get("case_count") or 0),
        "cases": row.get("cases") or [],
        "metadata": row.get("metadata") or {},
        "_verified": verified,
        "_catalog_version": catalog_version,
    }


def apply_dataset_fields(run: dict, fields: dict) -> None:
    """把数据集登记字段写入待入库批次。

    Agent 与 RAG 两条报告链路共用同一份字段映射，避免两处各写一份逐字逻辑。

    Args:
        run: 待入库批次字段（原地更新）。
        fields: 数据集登记字段，需含 dataset_id、name、version，可含 description、
            suite、status、content_sha256、case_count、cases、metadata。
    """
    run.update(
        {
            "dataset_id": fields["dataset_id"],
            "dataset_name": fields["name"],
            "dataset_version": fields["version"],
            "dataset_description": fields.get("description") or "",
            "dataset_suite": fields.get("suite") or "",
            "dataset_status": fields.get("status") or "frozen",
            "dataset_source_corpus_sha256": fields.get("source_corpus_sha256") or "",
            "dataset_content_sha256": fields.get("content_sha256") or "",
            "dataset_case_count": int(fields.get("case_count") or 0),
            "cases": fields.get("cases") or [],
            "dataset_metadata": fields.get("metadata") or {},
        }
    )


def _case_facets(
    definition: dict | None, item: dict | None, bare_case_id: str, *, status: str
) -> dict:
    """提取逐例判定的标准标识、分面与错误归因字段。"""
    defn = definition if isinstance(definition, dict) else {}
    src = item if isinstance(item, dict) else {}
    error_kind = str(src.get("error_kind") or "")
    if not error_kind and status == "unassessable":
        error_kind = "infra"
    return {
        "canonical_case_id": str(defn.get("canonical_case_id") or bare_case_id),
        "capability": str(defn.get("capability") or src.get("capability") or ""),
        "difficulty": str(defn.get("difficulty") or src.get("difficulty") or ""),
        "track": str(defn.get("track") or src.get("track") or ""),
        "error_kind": error_kind,
    }


def _numeric_scores(mapping: Any, keys: tuple[str, ...] | None = None) -> dict[str, float]:
    """提取非布尔数值指标字典，供逐例 metric_scores 入库。"""
    if not isinstance(mapping, dict):
        return {}
    items = ((key, mapping.get(key)) for key in keys) if keys is not None else mapping.items()
    scores: dict[str, float] = {}
    for key, raw_value in items:
        number = to_number(raw_value)
        if number is not None:
            scores[str(key)] = round(number, 6)
    return scores


def _apply_agent_overrides(
    tx: Any,
    run: dict,
    *,
    dataset_id: str | None,
    dataset_version: str | None,
    scope: str | None,
    mode: str | None,
) -> None:
    """应用显式口径/方式与数据集覆盖，并校验与报告内嵌版本一致。"""
    report_mode = run["mode"]
    if mode is not None and mode != report_mode:
        raise ValueError(f"报告执行方式 {report_mode} 与指定 --mode {mode} 不一致")
    run["scope"] = scope or run.get("scope") or "full"
    if dataset_id:
        row = get_evaluation_store().evaluation_center.dataset_row(tx, dataset_id)
        if row is None:
            raise ValueError(f"数据集未登记：{dataset_id}")
        if row["eval_kind"] != "agent":
            raise ValueError("评测类型与数据集不一致")
        if dataset_version and row["version"] != dataset_version:
            raise ValueError(f"数据集版本不一致：{row['version']} != {dataset_version}")
        computed = run.get("dataset_content_sha256") or ""
        registered = row.get("content_sha256") or ""
        if computed and registered and computed != registered:
            raise ValueError("报告内嵌数据集摘要与登记版本不一致")
        cases = row.get("cases") or run.get("cases") or []
        fields = _dataset_row_fields(row, verified=bool(registered), catalog_version=row["version"])
        fields["cases"] = cases
        apply_dataset_fields(run, fields)
        return
    if dataset_version and dataset_version != run.get("dataset_version"):
        fields = datasets.dataset_fields(dataset_version, AGENT_DATASET)
        apply_dataset_fields(run, fields)


def _agent_report(raw: dict) -> tuple[dict, list[dict]]:
    """按 Agent 既有口径投影批次与逐例判定，并补全分面与指标口径版本。"""
    from evals.agent_eval.publish import project_report

    run, rows = project_report(raw)
    run["metric_schema_version"] = evaluation_metrics.SCHEMA_VERSION
    run.setdefault("dataset_source_corpus_sha256", "")
    version = run.get("dataset_version")
    catalog_version = version or None
    cases_index = datasets.case_index(catalog_version, AGENT_DATASET) if catalog_version else {}
    raw_by_id = {
        str(item.get("case_id") or ""): item
        for item in (raw.get("case_results") or [])
        if isinstance(item, dict) and item.get("case_id")
    }
    for row in rows:
        case_id = str(row.get("case_id") or "")
        definition = cases_index.get(case_id)
        raw_item = raw_by_id.get(case_id)
        facets = _case_facets(definition, raw_item, case_id, status=str(row.get("status") or ""))
        for field in ("capability", "difficulty", "track"):
            if not facets[field] and row.get(field):
                facets[field] = str(row[field])
        row.update(facets)
        metric_scores = _numeric_scores((raw_item or {}).get("metric_scores"))
        score_num = to_number(row.get("score"))
        if not metric_scores and score_num is not None:
            metric_scores = {"score": round(score_num, 6)}
        row["metric_scores"] = metric_scores
    return run, rows


def _store_report_object(
    tx: Any, tenant_id: str, run_id: str, *, eval_kind: str, dataset_id: str | None, payload: bytes
) -> bool:
    """把原始报告字节写入对象存储。

    Args:
        tx: 评测中心事务句柄（调用方事务内）。
        tenant_id: 租户编号。
        run_id: 批次编号。
        eval_kind: 评测类型。
        dataset_id: 数据集编号。
        payload: 原始报告字节。

    Returns:
        是否新写入报告对象。
    """
    from taozhi.application.services import evaluation_commands

    return evaluation_commands.store_report(
        get_evaluation_store(),
        tx,
        tenant_id,
        run_id,
        eval_kind=eval_kind,
        dataset_id=dataset_id,
        payload=payload,
    )


def ensure_report_object(
    tx: Any, tenant_id: str, run_id: str, *, eval_kind: str, dataset_id: str | None, payload: bytes
) -> bool:
    """幂等补写原始报告对象：已登记且摘要一致时跳过，不一致时拒绝。"""
    recorded = get_evaluation_store().evaluation_center.run_report(tx, tenant_id, run_id)
    if recorded is not None:
        if recorded["sha256"] != sha256(payload).hexdigest():
            raise ValueError(f"同一批次的原始报告内容不一致：{run_id}")
        return False
    return _store_report_object(
        tx, tenant_id, run_id, eval_kind=eval_kind, dataset_id=dataset_id, payload=payload
    )


def _snapshot_suite_metadata(snapshot: dict, dataset_id: str) -> dict:
    """读取快照元数据中本次数据集所属套件的登记信息。

    Args:
        snapshot: 快照行。
        dataset_id: 本次批次的数据集编号。

    Returns:
        该数据集的套件登记元数据；快照未覆盖该数据集时返回空字典。
    """
    suites = (snapshot.get("metadata") or {}).get("suites") or []
    return next((item for item in suites if item.get("dataset_id") == dataset_id), {})


def _resolve_report_snapshot(
    tx: Any,
    tenant_id: str,
    owner_id: str,
    run: dict,
    rows: list[dict],
    *,
    snapshot_id: str | None,
    run_seq: int | None,
) -> dict:
    """解析并校验批次的数据集内容快照，无法关联快照时拒绝入库。

    触发阶段已固化快照则直接复用；否则按该版本已登记数据集即时创建。快照必须存在、
    覆盖本次数据集且带内容摘要，逐例结果还需与快照用例一致，任何一步不满足都拒绝入库。

    Args:
        tx: 评测中心事务句柄（调用方事务内）。
        tenant_id: 租户编号。
        owner_id: 批次发起人编号，作为即时创建快照的创建人。
        run: 待入库批次字段（含 dataset_id、dataset_version、eval_kind、scope、mode）。
        rows: 逐例判定列表，用于与快照用例比对。
        snapshot_id: 触发阶段固化的快照编号。
        run_seq: 触发阶段分配的运行序号；为空时在同一分组内顺延分配。

    Returns:
        含 dataset_snapshot_id 与 run_seq 的快照归属摘要。

    Raises:
        ValueError: 快照不存在、无法创建、缺少内容摘要，或逐例校验不通过时抛出。
    """
    store = get_evaluation_store().evaluation_center
    if snapshot_id:
        snapshot = store.dataset_snapshot_row(tx, tenant_id, snapshot_id)
        if snapshot is None:
            raise ValueError(f"数据集内容快照不存在：{snapshot_id}")
    else:
        try:
            snapshot = snapshots.ensure_snapshot(
                store,
                tx,
                tenant_id,
                run["eval_kind"],
                run["dataset_version"],
                run["dataset_id"],
                owner_id,
            )
        except ValueError as exc:
            raise ValueError(
                f"数据集版本 {run['dataset_version']} 无法固化内容快照，拒绝入库：{exc}"
            ) from exc
    if not snapshot or not snapshot.get("snapshot_id"):
        raise ValueError(f"数据集版本 {run['dataset_version']} 未能生成内容快照，拒绝入库")
    expected_sha = _snapshot_suite_metadata(snapshot, run["dataset_id"]).get("content_sha256")
    if not expected_sha:
        raise ValueError(f"数据集快照缺少 {run['dataset_id']} 的内容摘要，无法校验批次归属")
    if run.get("dataset_sha256") and run["dataset_sha256"] != expected_sha:
        raise ValueError("报告数据集摘要与快照不一致，可能使用了不同版本的数据集内容")
    snapshot_cases = store.dataset_snapshot_cases(tx, tenant_id, snapshot["snapshot_id"])
    snapshots.validate_report_cases(
        rows, snapshot_cases, run["eval_kind"], run["scope"], run["mode"]
    )
    resolved_seq = run_seq
    if resolved_seq is None:
        store.dataset_row_lock(tx, run["dataset_id"])
        resolved_seq = store.next_run_seq(
            tx, tenant_id, run["dataset_id"], run["eval_kind"], run["scope"], run["mode"]
        )
    return {
        "dataset_snapshot_id": snapshot["snapshot_id"],
        "run_seq": resolved_seq,
    }


def _ensure_run_profile(
    tx: Any,
    tenant_id: str,
    owner_id: str,
    run: dict,
    raw: dict,
    *,
    profile_id: str | None,
    notes: str,
) -> None:
    """登记批次的算法版本：显式编号优先，否则按报告内嵌算法信息登记。

    Args:
        tx: 评测中心事务句柄（调用方事务内）。
        tenant_id: 租户编号。
        owner_id: 批次发起人编号。
        run: 待入库批次字段（原地写入 profile_id）。
        raw: 报告对象，用于读取可选的 algorithm 段。
        profile_id: 显式指定的算法版本编号。
        notes: 算法版本备注。
    """
    if profile_id:
        run["profile_id"] = profiles.ensure_profile(
            tx,
            tenant_id,
            owner_id,
            run["eval_kind"],
            run["dataset_version"],
            explicit_profile_id=profile_id,
            notes=notes,
        )
        return
    algorithm = raw.get("algorithm") if isinstance(raw.get("algorithm"), dict) else None
    run["profile_id"] = profiles.ensure_profile(
        tx,
        tenant_id,
        owner_id,
        run["eval_kind"],
        run["dataset_version"],
        notes=notes,
        algorithm=algorithm,
    )


def _record_publish(
    tx: Any,
    tenant_id: str,
    owner_id: str,
    run: dict,
    rows: list[dict],
    *,
    payload: bytes,
    mark_baseline: bool,
    notes: str,
) -> bool:
    """原子写入批次、逐例判定、原始报告与审计，并按需锁定基线。

    Args:
        tx: 评测中心事务句柄（调用方事务内）。
        tenant_id: 租户编号。
        owner_id: 批次发起人编号。
        run: 已完整的批次字段。
        rows: 逐例判定列表。
        payload: 原始报告字节，用于对象存储。
        mark_baseline: 新建批次后是否锁定为基线。
        notes: 入库与基线备注。

    Returns:
        新建批次返回 True，已存在同摘要批次返回 False。
    """
    store = get_evaluation_store().evaluation_center
    created = store.insert_report(tx, tenant_id, owner_id, run, rows)
    if not created:
        return False
    _store_report_object(
        tx,
        tenant_id,
        run["run_id"],
        eval_kind=run["eval_kind"],
        dataset_id=run["dataset_id"],
        payload=payload,
    )
    store.insert_audit_log(
        tx,
        tenant_id,
        owner_id,
        "publish_run",
        run["run_id"],
        {
            "eval_kind": run["eval_kind"],
            "dataset_id": run["dataset_id"],
            "dataset_version": run["dataset_version"],
            "scope": run["scope"],
            "mode": run["mode"],
            "report_sha256": run["report_sha256"],
            "profile_id": run["profile_id"],
        },
    )
    if mark_baseline:
        baselines.set_baseline(
            tx, tenant_id, owner_id, run["run_id"], notes or "报告入库时锁定基线"
        )
    return True


def publish_report(
    path: Path,
    *,
    tenant_id: str,
    owner_id: str,
    kind: str = "auto",
    profile_id: str | None = None,
    mark_baseline: bool = False,
    dataset_id: str | None = None,
    dataset_version: str | None = None,
    scope: str | None = None,
    mode: str | None = None,
    notes: str = "",
    snapshot_id: str | None = None,
    run_seq: int | None = None,
    parent_run_id: str | None = None,
    trigger_note: str | None = None,
) -> dict:
    """校验报告并入库为评测批次，返回入库摘要。

    Args:
        path: 报告 JSON 文件路径。
        tenant_id: 租户编号。
        owner_id: 批次发起人编号。
        kind: 报告类型，auto 自动识别，或显式 agent/rag。
        profile_id: 显式指定的算法版本编号。
        mark_baseline: 入库成功后是否锁定为基线。
        dataset_id: 显式指定的数据集编号（Worker 触发时传入）。
        dataset_version: 显式指定的数据集版本。
        scope: 显式评测口径。
        mode: 显式执行方式。
        notes: 入库/基线备注。
        snapshot_id: 触发阶段固化的数据集内容快照编号。
        run_seq: 触发阶段分配的运行序号。
        parent_run_id: 重跑来源批次编号。
        trigger_note: 触发说明。

    Returns:
        含 run_id、created、gate_passed、eval_kind、dataset_id、dataset_version、scope、mode、
        report_sha256 的入库摘要。

    Raises:
        ValueError: 报告格式、数据集归属、内容摘要或数据集内容快照校验失败时抛出。
    """
    path = Path(path)
    payload = path.read_bytes()
    try:
        raw = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ValueError(f"报告不是合法 JSON：{path.name}") from exc
    if not isinstance(raw, dict):
        raise ValueError("报告内容必须是 JSON 对象")
    if scope is not None and scope not in SCOPE_VALUES:
        raise ValueError(f"评测口径非法：{scope}")
    if mode is not None and mode not in MODE_VALUES:
        raise ValueError(f"执行方式非法：{mode}")
    resolved_kind = detect_kind(raw, kind)
    payload_sha = sha256(payload).hexdigest()
    store = get_evaluation_store().evaluation_center
    with store.transaction() as tx:
        if resolved_kind == "agent":
            run, rows = _agent_report(raw)
            _apply_agent_overrides(
                tx,
                run,
                dataset_id=dataset_id,
                dataset_version=dataset_version,
                scope=scope,
                mode=mode,
            )
        else:
            from evals.center import rag_projection

            resolved_scope = (
                scope
                or (raw.get("scope") if raw.get("scope") in SCOPE_VALUES else None)
                or rag_projection.infer_scope(raw)
            )
            resolved_mode = mode or "live"
            dataset = rag_projection.resolve_rag_dataset(
                tx,
                raw,
                dataset_id=dataset_id,
                dataset_version=dataset_version,
                scope=resolved_scope,
                mode=resolved_mode,
            )
            run, rows = rag_projection.project_rag_report(
                raw,
                payload_sha,
                dataset,
                scope=resolved_scope,
                mode=resolved_mode,
                path=path,
            )
        if run.get("mode") not in REAL_EVAL_MODES:
            raise ValueError("评测中心只接收真实执行（live）报告，合成/回放结果不进入评测中心")
        run.update(
            _resolve_report_snapshot(
                tx, tenant_id, owner_id, run, rows, snapshot_id=snapshot_id, run_seq=run_seq
            )
        )
        run["parent_run_id"] = parent_run_id or None
        run["trigger_note"] = trigger_note or None
        _ensure_run_profile(tx, tenant_id, owner_id, run, raw, profile_id=profile_id, notes=notes)
        created = _record_publish(
            tx,
            tenant_id,
            owner_id,
            run,
            rows,
            payload=payload,
            mark_baseline=mark_baseline,
            notes=notes,
        )
    return {
        "run_id": run["run_id"],
        "created": bool(created),
        "gate_passed": bool(run["gate_passed"]),
        "eval_kind": run["eval_kind"],
        "dataset_id": run["dataset_id"],
        "dataset_version": run["dataset_version"],
        "dataset_snapshot_id": run.get("dataset_snapshot_id"),
        "run_seq": run.get("run_seq"),
        "scope": run["scope"],
        "mode": run["mode"],
        "report_sha256": run["report_sha256"],
    }
