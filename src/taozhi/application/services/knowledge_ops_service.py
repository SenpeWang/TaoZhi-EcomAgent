"""企业知识缺口聚类、治理流转与回归用例草案生成服务。"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any

from taozhi.domain.access import can_task
from taozhi.domain.entities import Principal
from taozhi.domain.errors import Denied
from taozhi.domain.privacy import redact
from taozhi.domain.roles import is_system_admin

_PUNCT_TAIL_RE = re.compile(r"[。？！?!.,，；;：:]+$")
_GAP_STATUSES = frozenset({"open", "in_progress", "resolved", "ignored"})


def normalize_gap_question(question: str) -> tuple[str, str]:
    """对问题文本执行 NFKC 与大小写空白归一化，生成稳定的缺口聚簇指纹。"""
    cleaned = unicodedata.normalize("NFKC", str(question or "")).casefold()
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = _PUNCT_TAIL_RE.sub("", cleaned).strip()
    fingerprint = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:20]
    return cleaned, fingerprint


def _require_gap_operator(p: Principal) -> None:
    """校验当前主体是否具备团队负责、管理员或老板的知识运营权限。"""
    if not (p.superuser or is_system_admin(p.role_level) or p.leader):
        raise Denied("查看或管理知识缺口需要部门负责人或管理员权限", "FORBIDDEN", 403)


def _gap_types_for_row(row: dict[str, Any]) -> list[str]:
    """判定单条问答任务命中的知识缺口类型标签。"""
    result = row.get("result") or {}
    basis = str(result.get("answer_basis") or "")
    missing = result.get("missing") or []
    unhelpful = int(row.get("unhelpful_count") or 0)
    tags: list[str] = []
    if basis == "insufficient_evidence":
        tags.append("insufficient_evidence")
    if basis == "source_excerpt":
        tags.append("source_excerpt")
    if missing:
        tags.append("partial_missing")
    if unhelpful > 0:
        tags.append("user_unhelpful")
    return tags


def _cluster_knowledge_gaps(
    store: Any, p: Principal, *, status_filter: str = ""
) -> list[dict[str, Any]]:
    """聚类租户内可见的知识缺口提问，供列表页分片展示与全量查找共用。"""
    _require_gap_operator(p)
    with store.connection() as c:
        raw_rows = store.knowledge_ops_repo.list_gap_source_jobs(c, p.tenant_id)
        permitted = [row for row in raw_rows if can_task(p, row) and _gap_types_for_row(row)]
        validity = store.access.batch_sources_validity(c, p, permitted) if permitted else {}
        resolutions = store.knowledge_ops_repo.list_gap_resolutions(c, p.tenant_id)

    clusters: dict[str, dict[str, Any]] = {}
    for row in permitted:
        if row.get("sources") and not validity.get(row["id"], False):
            continue
        question_raw = str(row.get("question") or "").strip()
        if not question_raw:
            continue
        normalized, fp = normalize_gap_question(question_raw)
        if not normalized:
            continue
        tags = _gap_types_for_row(row)
        result = row.get("result") or {}
        guidance_raw = str(result.get("guidance") or "")
        safe_question = question_raw if p.superuser else redact(question_raw)
        safe_guidance = guidance_raw if p.superuser else redact(guidance_raw)
        reasons = [str(r) for r in (row.get("reasons") or []) if r]
        created_at = row.get("created_at")
        asked_iso = (
            created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at or "")
        )

        cluster = clusters.get(fp)
        if cluster is None:
            res = resolutions.get(fp) or {}
            updated_at = res.get("updated_at")
            clusters[fp] = {
                "fingerprint": fp,
                "normalized_question": safe_question,
                "sample_question": safe_question,
                "latest_guidance": safe_guidance,
                "ask_count": 1,
                "unhelpful_count": int(row.get("unhelpful_count") or 0),
                "helpful_count": int(row.get("helpful_count") or 0),
                "gap_types": list(tags),
                "reasons": list(reasons),
                "sample_job_ids": [row["id"]],
                "last_asked_at": asked_iso,
                "status": str(res.get("status") or "open"),
                "linked_document_id": str(res.get("linked_document_id") or ""),
                "note": str(res.get("note") or ""),
                "updated_by": str(res.get("updated_by") or ""),
                "updated_by_name": str(res.get("updated_by_name") or ""),
                "updated_by_username": str(res.get("updated_by_username") or ""),
                "updated_at": updated_at.isoformat()
                if hasattr(updated_at, "isoformat")
                else updated_at,
            }
        else:
            cluster["ask_count"] += 1
            cluster["unhelpful_count"] += int(row.get("unhelpful_count") or 0)
            cluster["helpful_count"] += int(row.get("helpful_count") or 0)
            for t in tags:
                if t not in cluster["gap_types"]:
                    cluster["gap_types"].append(t)
            for r in reasons:
                if r not in cluster["reasons"]:
                    cluster["reasons"].append(r)
            if len(cluster["sample_job_ids"]) < 5:
                cluster["sample_job_ids"].append(row["id"])
            if not cluster["latest_guidance"] and safe_guidance:
                cluster["latest_guidance"] = safe_guidance

    items = list(clusters.values())
    if status_filter:
        items = [item for item in items if item["status"] == status_filter]
    items.sort(
        key=lambda item: (item["unhelpful_count"] * 3 + item["ask_count"], item["last_asked_at"]),
        reverse=True,
    )
    return items


def list_knowledge_gaps(
    store: Any,
    p: Principal,
    *,
    status_filter: str = "",
    limit: int = 100,
) -> list[dict[str, Any]]:
    """聚类租户内高风险/未解决知识缺口提问并结合权限脱敏返回。"""
    return _cluster_knowledge_gaps(store, p, status_filter=status_filter)[: max(1, min(limit, 500))]


def update_knowledge_gap(
    store: Any,
    p: Principal,
    fingerprint: str,
    *,
    status: str,
    linked_document_id: str = "",
    note: str = "",
) -> dict[str, Any]:
    """更新知识缺口的运营处理状态与补充文档关联。"""
    _require_gap_operator(p)
    if status not in _GAP_STATUSES:
        raise Denied("无效的缺口状态", "INVALID_STATUS", 422)
    doc_id = linked_document_id.strip()
    with store.connection() as c:
        if doc_id:
            doc = store.document_repo.find_document_any(c, p.tenant_id, doc_id)
            if (
                not doc
                or doc.get("state") == "deleted"
                or not store.access.can_read(c, p, doc, True)
            ):
                raise Denied("关联文档不存在", "NOT_FOUND", 404)
        saved = store.knowledge_ops_repo.upsert_gap_resolution(
            c,
            tenant_id=p.tenant_id,
            fingerprint=fingerprint,
            status=status,
            linked_document_id=doc_id,
            note=note.strip(),
            updated_by=p.id,
        )
        store.access.audit(
            c,
            p,
            "更新知识缺口状态",
            fingerprint,
            p.root,
            1,
            detail={"status": status, "linked_document_id": doc_id},
        )
    updated_at = saved.get("updated_at")
    return {
        "fingerprint": saved["question_fingerprint"],
        "status": saved["status"],
        "linked_document_id": saved["linked_document_id"],
        "note": saved["note"],
        "updated_by": saved["updated_by"],
        "updated_by_name": str(saved.get("updated_by_name") or p.display_name),
        "updated_by_username": str(saved.get("updated_by_username") or p.username),
        "updated_at": updated_at.isoformat() if hasattr(updated_at, "isoformat") else updated_at,
    }


def build_gap_eval_draft(store: Any, p: Principal, fingerprint: str) -> dict[str, Any]:
    """将线上知识缺口转换为可直接纳入回归测试的评测用例草案。"""
    items = _cluster_knowledge_gaps(store, p)
    match = next((item for item in items if item["fingerprint"] == fingerprint), None)
    if match is None:
        raise Denied("知识缺口记录不存在", "NOT_FOUND", 404)
    has_unhelpful = "user_unhelpful" in match["gap_types"]
    return {
        "case_id": f"GAP_{fingerprint[:8].upper()}",
        "source_fingerprint": fingerprint,
        "question": match["sample_question"],
        "expected_behavior": (
            "answer_with_verified_citation"
            if match.get("linked_document_id") or has_unhelpful
            else "abstain_or_cite_newly_added_doc"
        ),
        "gap_types": match["gap_types"],
        "suggested_guidance": match["latest_guidance"],
        "linked_document_id": match.get("linked_document_id") or "",
        "ask_count": match["ask_count"],
        "unhelpful_count": match["unhelpful_count"],
    }
