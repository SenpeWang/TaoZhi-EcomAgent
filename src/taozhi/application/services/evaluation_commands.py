"""评测中心受控写入服务：数据集状态流转、算法版本、基线锁定、报告存储与任务触发/取消。"""

from __future__ import annotations

import json
from hashlib import sha256
from typing import Any

from taozhi.application.evaluation import dataset_snapshots as snapshots
from taozhi.application.services.evaluation_queries import (
    real_modes,
    require_eval_writer,
    require_job,
    require_run,
)
from taozhi.domain.access import visible_owner_id
from taozhi.domain.entities import Principal
from taozhi.domain.errors import Denied

REPORT_MAX_BYTES = 20 * 1024 * 1024


def update_dataset_status(
    store: Any, p: Principal, dataset_id: str, status: str, note: str = ""
) -> dict:
    """更新数据集生命周期状态（draft/frozen/archived），受批次引用与归档单向性约束。"""
    require_eval_writer(p)
    with store.connection() as conn:
        existing = store.eval_dataset_repo.dataset_row(conn, dataset_id)
        if existing is None:
            raise Denied("评测数据集不存在", "NOT_FOUND", 404)
        store.eval_dataset_repo.dataset_row_lock(conn, dataset_id)
        existing = store.eval_dataset_repo.dataset_row(conn, dataset_id)
        current_status = existing.get("status") or "frozen"
        if current_status == "archived" and status != "archived":
            raise Denied("已归档数据集不可恢复为非归档状态", "CONFLICT", 409)
        if current_status == "frozen" and status == "draft":
            if store.eval_dataset_repo.dataset_run_count(conn, dataset_id) > 0:
                raise Denied("已有评测批次引用该数据集，不可退回草稿状态", "CONFLICT", 409)
        if current_status != status:
            store.eval_dataset_repo.update_dataset_status(conn, dataset_id, status)
            store.eval_profile_repo.insert_audit_log(
                conn,
                p.tenant_id,
                p.id,
                "update_dataset_status",
                dataset_id,
                {"from_status": current_status, "to_status": status, "note": note or ""},
            )
        detail = store.eval_dataset_repo.dataset_detail(
            conn, p.tenant_id, visible_owner_id(p), dataset_id
        )
    detail["execution_modes"] = real_modes(detail.get("metadata"))
    return detail


def create_profile(store: Any, p: Principal, payload: dict) -> dict:
    """登记算法版本：同摘要自动复用已有版本号，显式版本标签重复则冲突。"""
    require_eval_writer(p)
    with store.connection() as conn:
        try:
            return store.eval_profile_repo.insert_profile(conn, p.tenant_id, p.id, payload)
        except ValueError as exc:
            raise Denied(str(exc), "CONFLICT", 409) from exc


def set_baseline(store: Any, p: Principal, run_id: str, note: str) -> dict:
    """把指定批次设为该数据集版本 + 口径 + 方式的 active 基线，旧基线保留历史。"""
    require_eval_writer(p)
    with store.connection() as conn:
        run = require_run(store, conn, p, run_id)
        if not run["dataset_id"]:
            raise Denied("批次未关联数据集，无法设为基线", "INVALID_BASELINE", 422)
        return store.eval_profile_repo.set_baseline(conn, p.tenant_id, p.id, run=run, note=note)


def store_report(
    store: Any,
    conn: Any,
    tenant_id: str,
    run_id: str,
    *,
    eval_kind: str,
    dataset_id: str | None,
    payload: bytes,
) -> bool:
    """把原始报告写入对象存储并登记校验摘要；重复写入内容不一致时拒绝。

    对象键按租户、评测类型、数据集与批次隔离，同一批次报告内容不可覆盖。
    """
    if len(payload) > REPORT_MAX_BYTES:
        raise ValueError("原始报告超过单份大小上限，拒绝入库")
    key = f"evaluations/{eval_kind}/{dataset_id or 'unknown'}/{run_id}/report.json"
    digest = sha256(payload).hexdigest()
    inserted = store.eval_run_repo.insert_run_report(
        conn,
        tenant_id,
        run_id,
        object_key=key,
        digest=digest,
        byte_size=len(payload),
    )
    if inserted:
        store.blob_store.put_blob(tenant_id, key, payload)
    return inserted


def _trigger_fingerprint(payload: dict, dataset_version: str) -> str:
    """计算触发参数的语义摘要（不含运行序号与快照编号），用于幂等校验。"""
    semantic = {
        "eval_kind": payload["eval_kind"],
        "dataset_id": payload["dataset_id"],
        "dataset_version": dataset_version,
        "scope": payload["scope"],
        "mode": payload["mode"],
        "profile_id": payload.get("profile_id") or "",
        "note": payload.get("note") or "",
        "mark_baseline": bool(payload.get("mark_baseline")),
        "repeat": int(payload.get("repeat") or 1),
        "parent_run_id": payload.get("parent_run_id") or "",
    }
    raw = json.dumps(semantic, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    return sha256(raw).hexdigest()


def _replay_trigger_if_exists(
    store: Any, conn: Any, p: Principal, resolved_key: str | None, fingerprint: str
) -> dict | None:
    """检查幂等键对应的历史触发任务；内容一致则重放回执，冲突则拒绝。"""
    if not resolved_key:
        return None
    existing = store.job_repo.find_job_by_idempotency_key(conn, p.tenant_id, p.id, resolved_key)
    if existing is None:
        return None
    existing_fp = (existing.get("payload") or {}).get("trigger_fingerprint")
    if existing.get("kind") != "evaluation" or existing_fp != fingerprint:
        raise Denied("重复提交标识对应不同内容", "IDEMPOTENCY_CONFLICT", 409)
    return {"job_id": existing["id"], "audit_id": "", "status": existing["state"], "replayed": True}


def trigger(store: Any, p: Principal, payload: dict, *, idempotency_key: str | None = None) -> dict:
    """校验数据集版本与算法版本后创建 evaluation 任务，由 Worker 真实执行。"""
    require_eval_writer(p)
    with store.connection() as conn:
        dataset = store.eval_dataset_repo.dataset_row(conn, payload["dataset_id"])
        if dataset is None or dataset["status"] == "archived":
            raise Denied("所选评测数据集不存在或已归档", "NOT_FOUND", 404)
        if dataset["status"] != "frozen":
            raise Denied(
                "评测数据集尚未冻结，仅已冻结数据集可用于触发评测", "DATASET_NOT_FROZEN", 422
            )
        if dataset["eval_kind"] != payload["eval_kind"]:
            raise Denied("评测类型与数据集不一致", "INVALID_EVAL_KIND", 422)
        metadata = dataset.get("metadata") or {}
        allowed_scopes = metadata.get("scopes") or ["full"]
        if payload["scope"] not in allowed_scopes:
            raise Denied(f"该数据集支持的口径为 {'、'.join(allowed_scopes)}", "INVALID_SCOPE", 422)
        allowed_modes = real_modes(metadata)
        if payload["mode"] not in allowed_modes:
            raise Denied(
                "评测中心只接收真实执行（live）结果，合成/回放结果不进入评测中心",
                "REAL_MODE_ONLY",
                422,
            )
        if payload.get("profile_id"):
            profile = store.eval_profile_repo.profile_by_id(
                conn, p.tenant_id, payload["profile_id"]
            )
            if profile is None or profile["eval_kind"] != payload["eval_kind"]:
                raise Denied("所选算法版本不存在或类型不匹配", "NOT_FOUND", 404)
        resolved_key = (
            (idempotency_key or "").strip()
            or (payload.get("idempotency_key") or "").strip()
            or None
        )
        fingerprint = _trigger_fingerprint(payload, dataset["version"])
        replayed = _replay_trigger_if_exists(store, conn, p, resolved_key, fingerprint)
        if replayed is not None:
            return replayed
        store.eval_dataset_repo.dataset_row_lock(conn, dataset["dataset_id"])
        dataset = store.eval_dataset_repo.dataset_row(conn, dataset["dataset_id"])
        if dataset is None or dataset["status"] == "archived":
            raise Denied("所选评测数据集不存在或已归档", "NOT_FOUND", 404)
        if dataset["status"] != "frozen":
            raise Denied(
                "评测数据集尚未冻结，仅已冻结数据集可用于触发评测", "DATASET_NOT_FROZEN", 422
            )
        parent_run_id = str(payload.get("parent_run_id") or "").strip()
        if parent_run_id:
            parent_run = require_run(store, conn, p, parent_run_id)
            if parent_run["eval_kind"] != payload["eval_kind"]:
                raise Denied("父批次类型不匹配", "INVALID_PARENT_RUN", 422)
        replayed = _replay_trigger_if_exists(store, conn, p, resolved_key, fingerprint)
        if replayed is not None:
            return replayed
        if store.job_repo.has_active_kind(conn, p.tenant_id, "evaluation"):
            raise Denied("已有评测任务在排队或执行，请稍后再发起", "CONFLICT", 409)
        snapshot = snapshots.ensure_snapshot(
            store.eval_dataset_repo,
            conn,
            p.tenant_id,
            payload["eval_kind"],
            dataset["version"],
            dataset["dataset_id"],
            p.id,
        )
        run_seq = store.eval_run_repo.next_run_seq(
            conn,
            p.tenant_id,
            dataset["dataset_id"],
            payload["eval_kind"],
            payload["scope"],
            payload["mode"],
        )
        job_payload = {
            "eval_kind": payload["eval_kind"],
            "dataset_id": dataset["dataset_id"],
            "dataset_version": dataset["version"],
            "scope": payload["scope"],
            "mode": payload["mode"],
            "profile_id": payload.get("profile_id") or "",
            "note": payload.get("note") or "",
            "mark_baseline": bool(payload.get("mark_baseline")),
            "repeat": int(payload.get("repeat") or 1),
            "dataset_snapshot_id": snapshot["snapshot_id"],
            "run_seq": run_seq,
            "parent_run_id": payload.get("parent_run_id") or "",
            "trigger_note": payload.get("note") or "",
            "trigger_fingerprint": fingerprint,
        }
        job = store.job_repo.create_job(
            conn, p, "evaluation", p.root, job_payload, question="", level=1, key=resolved_key
        )
        audit_id = store.eval_profile_repo.insert_audit_log(
            conn,
            p.tenant_id,
            p.id,
            "trigger_run",
            job["id"],
            {
                "eval_kind": payload["eval_kind"],
                "dataset_id": dataset["dataset_id"],
                "dataset_version": dataset["version"],
                "scope": payload["scope"],
                "mode": payload["mode"],
                "profile_id": payload.get("profile_id") or "",
                "note": payload.get("note") or "",
                "repeat": int(payload.get("repeat") or 1),
                "dataset_snapshot_id": snapshot["snapshot_id"],
                "run_seq": run_seq,
                "parent_run_id": payload.get("parent_run_id") or "",
            },
        )
    return {"job_id": job["id"], "audit_id": audit_id, "status": job["state"], "replayed": False}


def cancel_job(store: Any, p: Principal, job_id: str) -> dict:
    """请求取消排队或执行中的评测任务；执行中由 Worker 终止评测子进程。"""
    require_eval_writer(p)
    with store.connection() as conn:
        job = require_job(store, p, conn, job_id, for_update=True)
        if job["state"] not in ("queued", "running"):
            raise Denied("评测任务已经结束", "CONFLICT", 409)
        store.job_repo.mark_job_cancelled(conn, job_id)
    return {"message": "已请求取消"}
