"""按任务租约解析授权原件、保存版本切片并提交发布审批。"""

from __future__ import annotations

from typing import Any

from taozhi.application.common.task_guard import validate_task_execution
from taozhi.domain.errors import Denied


def _build_context_header(doc: dict[str, Any]) -> str:
    """从文档标题、分类、适用渠道与有效期构造切片上下文头信息。"""
    parts: list[str] = []
    title = str(doc.get("title") or "").strip()
    if title:
        parts.append(f"《{title}》")
    category = str(doc.get("category") or "").strip()
    if category:
        parts.append(f"分类:{category}")
    channel = str(doc.get("channel") or "").strip()
    if channel:
        parts.append(f"渠道:{channel}")
    eff = doc.get("effective_from")
    exp = doc.get("expires_at")
    if eff or exp:
        parts.append(f"有效期:{eff or ''}~{exp or ''}")
    return " ".join(parts)


def process_ingestion_job(store: Any, job: dict[str, Any]) -> None:
    """执行文档解析、语义切片、向量编码与发布审批流提交。"""
    state = {"job_id": job["id"], "run_version": job["run_version"]}
    p, _ = validate_task_execution(state, "解析资料与登记来源", 35)
    with store.connection() as c:
        d = store.access.get_document(c, p, job["payload"]["document_id"])
        if not store.access.can_write(c, p, d) or d["current_version"] != job["payload"]["version"]:
            raise Denied("资料版本或写权限已变化", "STALE", 409)
        v = store.document_repo.get_document_version(c, d["id"], d["current_version"])
    if v["blob_name"]:
        body, pages = store.ingest.parse(
            store.blob_store.open_blob(p.tenant_id, v["blob_name"]), v["mime_type"]
        )
    else:
        body, pages = v["body"], [(0, v["body"])]
    context_header = _build_context_header(d)
    chunks = store.ingest.split(pages, d["id"], d["current_version"], context_header=context_header)
    with store.connection() as c:
        vectors = store.index_cache.encode_index(
            c, p.tenant_id, [(d["title"], ch["text"]) for ch in chunks]
        )
    validate_task_execution(state, "建立版本索引与发布申请", 75)
    with store.connection() as c:
        locked_job = store.job_repo.get_job_by_id(c, job["id"], for_update=True)
        locked_doc = store.document_repo.lock_document(c, d["id"])
        d = store.access.get_document(c, p, d["id"])
        if (
            not locked_job
            or locked_job["run_version"] != job["run_version"]
            or locked_job["state"] != "running"
            or locked_doc["state"] == "deleted"
            or locked_doc["current_version"] != v["version"]
            or not store.access.can_write(c, p, d)
        ):
            raise Denied("执行版本或权限已失效", "STALE", 409)
        store.document_repo.replace_version_chunks_and_mentions(
            c,
            tenant_id=p.tenant_id,
            doc_id=d["id"],
            version=v["version"],
            body=body,
            chunks=chunks,
            vectors=vectors,
        )
        store.document_repo.mark_document_review(c, d["id"])
        required = "boss" if d["level"] == 3 or d["scope"] == "company" else "leader"
        store.admin_repo.create_approval(
            c,
            p,
            "publish",
            d["id"],
            {"expected_acl": d["acl_version"], "expected_version": v["version"]},
            d["node_id"],
            required,
        )
        store.job_repo.complete_job(
            c,
            tenant_id=p.tenant_id,
            job_id=job["id"],
            run_version=job["run_version"],
            state="completed",
            stage="解析完成，等待发布审核",
        )
