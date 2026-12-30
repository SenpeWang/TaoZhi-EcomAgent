"""资料上传、版本编辑、权限策略与知识地图应用服务。"""

from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from taozhi.config import load_config
from taozhi.domain.access import (
    evaluate_download_permission,
    evaluate_read_permission,
    evaluate_write_permission,
)
from taozhi.domain.entities import Principal
from taozhi.domain.errors import Denied
from taozhi.domain.privacy import redact
from taozhi.domain.roles import is_system_admin

_LOG = logging.getLogger(__name__)

_MIME_EXT_MAP = {
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "text/markdown": "md",
    "text/plain": "txt",
}


def _iso_date(value: Any) -> str | None:
    """将日期对象或日期字符串统一格式化为 ISO 日期串。"""
    if value is None or value == "":
        return None
    if isinstance(value, (date, datetime)):
        return value.date().isoformat() if isinstance(value, datetime) else value.isoformat()
    return str(value)[:10]


def _governance_metadata(document: dict[str, Any]) -> dict[str, Any]:
    """提取文档时效与渠道分类治理字段供列表和详情视图展示。"""
    return {
        "lifecycle_status": str(document.get("lifecycle_status") or "active"),
        "effective_from": _iso_date(document.get("effective_from")),
        "expires_at": _iso_date(document.get("expires_at")),
        "channel": str(document.get("channel") or ""),
        "category": str(document.get("category") or ""),
    }


def list_documents(store: Any, p: Principal, *, title_query: str = "") -> list[dict[str, Any]]:
    """列出当前用户有权阅读的未删除资料清单。"""
    with store.connection() as c:
        rows = store.document_repo.list_active_documents(c, p, title_query)
        result = []
        for document in rows:
            grant = document["user_grant"]
            if not evaluate_read_permission(p, document, grant, include_draft=True):
                continue
            item = {
                key: document[key]
                for key in (
                    "id",
                    "title",
                    "scope",
                    "node_id",
                    "level",
                    "state",
                    "current_version",
                    "acl_version",
                    "ai_allowed",
                    "download_allowed",
                    "updated_at",
                    "error",
                    "mime_type",
                    "doc_kind",
                )
            }
            item.update(
                **_governance_metadata(document),
                node_name=p.nodes.get(document["node_id"], {}).get("name", ""),
                can_write=evaluate_write_permission(p, document, grant),
                can_download=evaluate_download_permission(p, document, grant),
                can_policy=p.superuser
                or is_system_admin(p.role_level)
                or p.manages(document["node_id"]),
            )
            result.append(item)
        return result


def create_document_draft(
    store: Any,
    p: Principal,
    *,
    title: str,
    body: str,
    node_id: str,
    scope: str,
    level: int,
    blob: str | None = None,
    mime: str = "text/plain",
    lifecycle_status: str = "active",
    effective_from: Any = None,
    expires_at: Any = None,
    channel: str = "",
    category: str = "",
) -> dict[str, str]:
    """创建资料第 1 版草稿并异步入队解析任务。"""
    if node_id not in p.nodes:
        raise Denied("组织不存在", "INVALID", 400)
    if scope == "company" and node_id != p.root:
        raise Denied("公司共享资料必须归属公司", "INVALID", 400)
    allowed = (
        p.superuser
        or (p.manages(node_id) and scope != "company" and level <= 2)
        or (is_system_admin(p.role_level) and scope == "company" and level == 1)
    )
    if not allowed:
        raise Denied("不能在该范围创建资料")
    did = store.job_repo.generate_id("doc")
    with store.connection() as c:
        store.document_repo.insert_document_draft(
            c,
            doc_id=did,
            tenant_id=p.tenant_id,
            node_id=node_id,
            creator_id=p.id,
            title=title,
            body=body,
            scope=scope,
            level=level,
            blob=blob,
            mime=mime,
            lifecycle_status=lifecycle_status,
            effective_from=effective_from,
            expires_at=expires_at,
            channel=channel.strip(),
            category=category.strip(),
        )
        job = store.job_repo.create_job(
            c, p, "ingest", node_id, {"document_id": did, "version": 1}, level=level
        )
        store.access.audit(c, p, "创建资料草稿", did, node_id, level)
    return {"id": did, "task_id": job["id"], "message": "资料正在解析，审核发布后才可见"}


def upload_document_blob(
    store: Any,
    p: Principal,
    *,
    filename: str,
    content: bytes,
    title: str,
    node_id: str,
    scope: str,
    level: int,
    lifecycle_status: str = "active",
    effective_from: Any = None,
    expires_at: Any = None,
    channel: str = "",
    category: str = "",
) -> dict[str, str]:
    """校验上传附件、写入对象存储并触发文档解析入库。"""
    mime = store.ingest.validate_upload(filename, content)
    blob_name = f"{store.job_repo.generate_id('blob')}.{_MIME_EXT_MAP[mime]}"
    blob_store = store.blob_store
    blob_store.put_blob(p.tenant_id, blob_name, content)
    try:
        return create_document_draft(
            store,
            p,
            title=title,
            body="待解析附件",
            node_id=node_id,
            scope=scope,
            level=level,
            blob=blob_name,
            mime=mime,
            lifecycle_status=lifecycle_status,
            effective_from=effective_from,
            expires_at=expires_at,
            channel=channel,
            category=category,
        )
    except Exception:
        blob_store.remove_blob(p.tenant_id, blob_name)
        raise


def get_document_detail(store: Any, p: Principal, doc_id: str) -> dict[str, Any]:
    """读取资料详情与当前版本正文（非老板视角执行敏感字段脱敏）。"""
    with store.connection() as c:
        d = store.access.get_document(c, p, doc_id)
        grant = store.access.require_document_read(c, p, d)
        v = store.document_repo.get_document_version(c, d["id"], d["current_version"])
        redacted_body = redact(v["body"])
        return dict(
            **{
                k: d[k]
                for k in (
                    "id",
                    "title",
                    "scope",
                    "node_id",
                    "level",
                    "state",
                    "current_version",
                    "acl_version",
                    "ai_allowed",
                    "download_allowed",
                    "error",
                )
            },
            **_governance_metadata(d),
            body=v["body"] if p.superuser else redacted_body,
            can_write=evaluate_write_permission(p, d, grant)
            and (p.superuser or v["body"] == redacted_body),
            can_download=evaluate_download_permission(p, d, grant),
            mime_type=v["mime_type"],
            has_original=bool(v["blob_name"]),
        )


_VECTOR_PREVIEW_DIMS = 24


def get_document_chunks(store: Any, p: Principal, doc_id: str) -> dict[str, Any]:
    """读取文档当前版本的切片、页码与词嵌入摘要，供原文/向量对照查看。

    切片文本与正文遵循同一脱敏规则；向量对具备阅读权限的成员可见，
    只返回实际向量维度与前若干维预览，不返回无法溯源的模型名或恒等范数。
    """
    with store.connection() as c:
        d = store.access.get_document(c, p, doc_id)
        store.access.require_document_read(c, p, d)
        rows = store.document_repo.list_version_chunks_with_vectors(
            c, d["id"], d["current_version"]
        )
    items: list[dict[str, Any]] = []
    dim = 0
    for row in rows:
        vector = store.embedding.to_vector(row.get("embedding"))
        has_vector = vector is not None and len(vector) > 0
        if has_vector:
            dim = len(vector)
        items.append(
            {
                "id": row["id"],
                "ordinal": row["ordinal"],
                "page": row["page"],
                "chars": len(row["text"]),
                "text": row["text"] if p.superuser else redact(row["text"]),
                "embedded": has_vector,
                "dim": len(vector) if has_vector else 0,
                "preview": (
                    [round(float(v), 4) for v in vector[:_VECTOR_PREVIEW_DIMS]]
                    if has_vector
                    else []
                ),
            }
        )
    embedded = sum(1 for item in items if item["embedded"])
    return {
        "version": d["current_version"],
        "state": d["state"],
        "total": len(items),
        "embedded": embedded,
        "dim": dim,
        "items": items,
    }


def list_document_versions(store: Any, p: Principal, doc_id: str) -> list[dict[str, Any]]:
    """按历史策略快照权限过滤并返回资料版本历史。"""
    with store.connection() as c:
        d = store.access.get_document(c, p, doc_id)
        grant = store.access.require_document_read(c, p, d)
        result = []
        for v in store.document_repo.list_document_versions(c, p.tenant_id, d["id"]):
            historic = {**d, **v["policy"]}
            if v["version"] == d["current_version"] or evaluate_read_permission(
                p, historic, grant, include_draft=True
            ):
                item = {k: v[k] for k in ("version", "title", "body", "created_at", "content_hash")}
                if not p.superuser:
                    item["body"] = redact(item["body"])
                result.append(item)
        return result


def edit_document(
    store: Any, p: Principal, doc_id: str, *, title: str, body: str, version: int
) -> dict[str, str]:
    """基于乐观锁创建资料新修订版本、失效缓存并重新解析索引。"""
    with store.connection() as c:
        d = store.access.get_document(c, p, doc_id)
        if not store.access.can_write(c, p, d):
            raise Denied("没有资料写权限")
        locked = store.document_repo.lock_document(c, d["id"])
        original = store.document_repo.get_document_version(c, d["id"], locked["current_version"])[
            "body"
        ]
        if not p.superuser and original != redact(original):
            raise Denied("资料包含敏感字段，原文编辑需要老板身份", "FIELD_WRITE_RESTRICTED", 403)
        if locked["current_version"] != version:
            raise Denied("资料已被修改，请刷新后重试", "VERSION_CONFLICT", 409)
        next_ver = version + 1
        store.document_repo.insert_document_revision(
            c,
            tenant_id=p.tenant_id,
            doc_id=d["id"],
            version=next_ver,
            title=title,
            body=body,
            actor_id=p.id,
            policy={k: d[k] for k in ("node_id", "scope", "level")},
        )
        store.admin_repo.invalidate_authorization(c, p.tenant_id)
        job = store.job_repo.create_job(
            c,
            p,
            "ingest",
            d["node_id"],
            {"document_id": d["id"], "version": next_ver},
            level=d["level"],
        )
        store.access.audit(
            c, p, "编辑资料版本", d["id"], d["node_id"], d["level"], detail={"version": next_ver}
        )
    try:
        store.semantic_cache().invalidate(p.tenant_id, document_id=d["id"])
    except Exception as exc:
        _LOG.warning("编辑文档后清理语义缓存失败 (%s): %s", d["id"], exc)
    return {"message": "新版本正在解析，等待发布审核", "task_id": job["id"]}


def delete_document(store: Any, p: Principal, doc_id: str) -> dict[str, str]:
    """逻辑删除资料并在事务提交后清理语义缓存与 ES 索引切片。"""
    with store.connection() as c:
        d = store.access.get_document(c, p, doc_id)
        if not store.access.can_write(c, p, d):
            raise Denied("没有资料删除权限")
        locked = store.document_repo.lock_document(c, d["id"])
        if locked["state"] == "deleted":
            raise Denied("资料不存在或无权访问", "NOT_FOUND", 404)
        store.document_repo.mark_document_deleted(c, d["id"])
        store.admin_repo.invalidate_authorization(c, p.tenant_id)
        store.access.audit(c, p, "删除资料", d["id"], d["node_id"], d["level"])
        es_outbox_id = store.document_repo.enqueue_es_outbox(
            c,
            p.tenant_id,
            d["id"],
            int(locked.get("published_version") or locked["current_version"]),
            "delete",
        )
    try:
        store.semantic_cache().invalidate(p.tenant_id, document_id=d["id"])
    except Exception as exc:
        _LOG.warning("删除文档后清理语义缓存失败 (%s): %s", d["id"], exc)
    try:
        if store.es_index.available():
            store.es_index.delete_chunks(d["id"], tenant_id=p.tenant_id)
            with store.connection() as c:
                store.document_repo.mark_es_outbox_done(c, es_outbox_id)
    except Exception as exc:
        _LOG.warning("删除文档时同步清理 ES 切片失败 (%s): %s", d["id"], exc)
    return {"message": "资料已删除，历史来源不再可用"}


def request_policy_change(store: Any, p: Principal, doc_id: str, data: dict[str, Any]) -> dict:
    """发起文档密级/归属/AI 与下载及有效期渠道策略变更审批。"""
    normalized = {
        key: (_iso_date(val) if key in ("effective_from", "expires_at") else val)
        for key, val in data.items()
    }
    with store.connection() as c:
        d = store.access.get_document(c, p, doc_id)
        if not (p.superuser or is_system_admin(p.role_level) or p.manages(d["node_id"])):
            raise Denied()
        if normalized.get("node_id", d["node_id"]) not in p.nodes:
            raise Denied("组织无效", "INVALID", 400)
        scope = normalized.get("scope", d["scope"])
        node = normalized.get("node_id", d["node_id"])
        if scope == "company" and node != p.root:
            raise Denied("公司共享资料应归属公司", "INVALID", 400)
        eff = normalized.get("effective_from", _iso_date(d.get("effective_from")))
        exp = normalized.get("expires_at", _iso_date(d.get("expires_at")))
        if eff and exp and exp < eff:
            raise Denied("失效日期不能早于生效日期", "INVALID", 400)
        return store.admin_repo.create_approval(
            c,
            p,
            "document_policy",
            d["id"],
            dict(
                **normalized, expected_acl=d["acl_version"], expected_version=d["current_version"]
            ),
            d["node_id"],
        )


def get_permission_status(store: Any, p: Principal, doc_id: str) -> dict[str, Any]:
    """系统管理员/老板查询文档实时权限与密级配置。"""
    store.access.require_system(p)
    with store.connection() as c:
        d = store.access.get_document(c, p, doc_id)
        store.access.audit(c, p, "查询资料授权配置", d["id"], system=True)
        return {
            k: d[k]
            for k in (
                "id",
                "scope",
                "node_id",
                "level",
                "state",
                "current_version",
                "acl_version",
                "ai_allowed",
                "download_allowed",
            )
        }


def list_grants(store: Any, p: Principal, doc_id: str) -> list[dict[str, Any]]:
    """查询文档显式特例授权明细。"""
    with store.connection() as c:
        d = store.access.get_document(c, p, doc_id)
        if not (p.superuser or is_system_admin(p.role_level) or p.manages(d["node_id"])):
            raise Denied()
        return store.document_repo.list_document_grants(c, p.tenant_id, d["id"])


def request_grant_change(
    store: Any,
    p: Principal,
    doc_id: str,
    *,
    user_id: str,
    expires_at: datetime | None,
    payload_json: dict[str, Any],
) -> dict:
    """发起单文档显式授权或吊销审批申请。"""
    if expires_at and (expires_at.tzinfo is None or expires_at <= datetime.now(timezone.utc)):
        raise Denied("授权到期时间须为未来时间", "INVALID_EXPIRY", 400)
    with store.connection() as c:
        d = store.access.get_document(c, p, doc_id)
        if not (p.superuser or is_system_admin(p.role_level) or p.manages(d["node_id"])):
            raise Denied()
        if not store.admin_repo.get_user(c, p.tenant_id, user_id, active_only=True):
            raise Denied("授权人员无效", "INVALID", 400)
        return store.admin_repo.create_approval(
            c,
            p,
            "grant",
            d["id"],
            dict(
                **payload_json, expected_acl=d["acl_version"], expected_version=d["current_version"]
            ),
            d["node_id"],
        )


def request_document_access(store: Any, p: Principal, doc_id: str) -> dict[str, str]:
    """员工自助发起已发布文档阅读权限申请。"""
    with store.connection() as c:
        d = store.document_repo.get_published_document(c, p.tenant_id, doc_id)
        if d:
            store.admin_repo.create_approval(
                c,
                p,
                "grant",
                doc_id,
                {
                    "user_id": p.id,
                    "can_download": False,
                    "can_write": False,
                    "effect": "allow",
                    "expected_acl": d["acl_version"],
                    "expected_version": d["current_version"],
                },
                d["node_id"],
            )
    return {"message": "申请已提交，资料负责人确认后可开放访问"}


def prepare_download(store: Any, p: Principal, doc_id: str) -> dict[str, Any]:
    """校验下载权限、记录下载审计并生成脱敏文本或原始附件下载描述。"""
    with store.connection() as c:
        d = store.access.get_document(c, p, doc_id)
        if not store.access.can_download(c, p, d):
            raise Denied("没有资料下载权限", "NOT_FOUND", 404)
        v = store.document_repo.get_document_version(c, d["id"], d["current_version"])
        store.access.audit(c, p, "下载资料", d["id"], d["node_id"], d["level"])
    if v["blob_name"]:
        if not p.superuser:
            return {
                "kind": "text",
                "filename": f"{d['title']}.txt",
                "content": redact(v["body"]),
            }
        cfg = load_config()
        blobs = store.blob_store
        if cfg.minio_public_endpoint:
            url = blobs.presign_url(p.tenant_id, v["blob_name"])
            if url:
                return {"kind": "redirect", "url": url}
        ext = Path(v["blob_name"]).suffix or f".{_MIME_EXT_MAP.get(v['mime_type'], 'bin')}"
        try:
            data = blobs.open_blob(p.tenant_id, v["blob_name"])
        except Exception as exc:
            raise Denied("附件不可用", "NOT_FOUND", 404) from exc
        return {
            "kind": "blob",
            "data": data,
            "media_type": v["mime_type"],
            "filename": d["title"] + ext,
        }
    return {
        "kind": "text",
        "filename": f"{d['title']}.txt",
        "content": v["body"] if p.superuser else redact(v["body"]),
    }


def prepare_original_preview(store: Any, p: Principal, doc_id: str) -> dict[str, Any]:
    """校验文档阅读与敏感字段查看权限后返回归档原件，供浏览器内联查看。"""
    with store.connection() as c:
        d = store.access.get_document(c, p, doc_id)
        store.access.require_document_read(c, p, d)
        v = store.document_repo.get_document_version(c, d["id"], d["current_version"])
        if not v["blob_name"]:
            raise Denied("该资料没有归档原件", "NOT_FOUND", 404)
        body = str(v.get("body") or "")
        if not p.superuser and body != redact(body):
            raise Denied("资料包含敏感字段，原件查看需要老板身份", "FIELD_READ_RESTRICTED", 403)
        store.access.audit(c, p, "预览资料原件", d["id"], d["node_id"], d["level"])
    try:
        data = store.blob_store.open_blob(p.tenant_id, v["blob_name"])
    except Exception as exc:
        raise Denied("原件不可用", "NOT_FOUND", 404) from exc
    return {
        "data": data,
        "media_type": v["mime_type"],
        "filename": d["title"] + (Path(v["blob_name"]).suffix or ".bin"),
    }


_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _load_docx_original(store: Any, p: Principal, doc_id: str) -> bytes:
    """校验文档阅读权限、记录预览审计并返回当前版本的 DOCX 原件字节。"""
    with store.connection() as c:
        d = store.access.get_document(c, p, doc_id)
        store.access.require_document_read(c, p, d)
        v = store.document_repo.get_document_version(c, d["id"], d["current_version"])
        if not v["blob_name"] or v["mime_type"] != _DOCX_MIME:
            raise Denied("该资料没有 DOCX 原件", "NOT_FOUND", 404)
        store.access.audit(c, p, "预览 DOCX 原件", d["id"], d["node_id"], d["level"])
    try:
        return store.blob_store.open_blob(p.tenant_id, v["blob_name"])
    except Exception as exc:
        raise Denied("原件不可用", "NOT_FOUND", 404) from exc


def render_document_docx(store: Any, p: Principal, doc_id: str) -> dict[str, str]:
    """把 DOCX 原件渲染为 HTML 片段，非老板视角对敏感字段脱敏。"""
    html = store.docx_html.render_docx_html(_load_docx_original(store, p, doc_id))
    if not getattr(p, "superuser", False):
        html = redact(html)
    return {"html": html}


def list_knowledge_map(store: Any, p: Principal) -> list[dict[str, Any]]:
    """读取当前用户可见的已发布文档实体关联图谱。"""
    with store.connection() as c:
        return store.document_repo.list_visible_mentions(c, p)
