"""账号、组织架构、审批工作流、系统状态与审计应用服务。"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from taozhi import __version__ as APP_VERSION
from taozhi.domain.roles import is_system_admin

_LOG = logging.getLogger(__name__)

from taozhi.config import get_settings, load_config
from taozhi.domain.entities import Principal
from taozhi.domain.errors import Denied
from taozhi.domain.passwords import hash_password, verify_password


def public_user(row: dict) -> dict[str, Any]:
    """裁剪用户行中的敏感字段，仅保留对外安全视图。"""
    return {
        k: row[k]
        for k in (
            "id",
            "username",
            "display_name",
            "system_admin",
            "active",
            "must_change",
            "version",
        )
    }


def get_portal_info(
    store: Any,
) -> dict[str, Any]:
    """查询工作台基本信息及（若开启）内网快捷登录账号列表。"""
    cfg = load_config()
    with store.connection() as c:
        t = store.admin_repo.find_tenant_by_code(c, cfg.tenant_code)
        data: dict[str, Any] = {
            "name": t["name"] if t else "企业智能协作工作台",
            "mode": cfg.mode,
            "tenant_code": cfg.tenant_code,
        }
        if cfg.quick_login and t:
            rows = store.admin_repo.list_quick_login_rows(c, t["id"])
            default = cfg.quick_login_password if cfg.quick_login_passwords else ""
            creds: dict[str, Any] = {}
            if cfg.quick_login_passwords and not default:
                cred_path = cfg.runtime_dir / "accounts.json"
                try:
                    creds = json.loads(cred_path.read_text()) if cred_path.exists() else {}
                except Exception as exc:
                    _LOG.warning("读取快捷登录凭据文件失败 (%s): %s", cred_path, exc)
                    creds = {}
            result = []
            for r in rows:
                item: dict[str, Any] = {
                    "username": r["username"],
                    "display_name": r["display_name"],
                    "role": "admin" if r["system_admin"] else (r["roles"] or "-"),
                }
                if default:
                    item["password"] = default
                elif creds:
                    item["password"] = creds.get(r["username"], {}).get("password", "")
                result.append(item)
            data["quick_accounts"] = result
    return data


def revoke_user_session(store: Any, p: Principal, session_hash: str) -> dict[str, str]:
    """吊销当前会话并记录退出审计。"""
    with store.connection() as c:
        store.admin_repo.revoke_session(c, session_hash)
        store.access.audit(c, p, "退出登录", system=True)
    return {"message": "已退出登录"}


def change_own_password(
    store: Any, p: Principal, current_password: str, new_password: str
) -> dict[str, str]:
    """校验原口令并修改当前用户自身口令，同时清理引导口令缓存。"""
    cfg = load_config()
    with store.connection() as c:
        row = store.admin_repo.get_user_by_id_for_update(c, p.id)
        if not row or not verify_password(current_password, row["password_hash"]):
            raise Denied("原密码不正确", "INVALID_PASSWORD", 400)
        if verify_password(new_password, row["password_hash"]):
            raise Denied("新密码不能与原密码相同", "INVALID_PASSWORD", 400)
        store.admin_repo.update_user_password(
            c, p.id, hash_password(new_password, cfg.mode), must_change=False
        )
        store.admin_repo.invalidate_authorization(c, p.tenant_id, p.id)
        store.access.audit(c, p, "修改本人密码", p.id, system=True)
    for private in cfg.runtime_dir.glob("bootstrap-*.json"):
        try:
            if json.loads(private.read_text()).get("user_id") == p.id:
                private.unlink()
        except (OSError, ValueError) as exc:
            _LOG.debug("清理历史引导密码文件跳过 (%s): %s", private, exc)
    return {"message": "密码已修改，请重新登录"}


def create_organization(store: Any, p: Principal, *, name: str, kind: str, parent_id: str) -> dict:
    """在系统管理员/老板权限下新增部门或小组节点。"""
    store.access.require_system(p)
    if kind not in ("department", "team"):
        raise Denied("仅支持创建部门或小组", "INVALID_ORGANIZATION", 400)
    parent = p.nodes.get(parent_id)
    if (
        not parent
        or (kind == "department" and parent["kind"] != "company")
        or (kind == "team" and parent["kind"] != "department")
    ):
        raise Denied("部门应属于公司，小组应属于部门", "INVALID_ORGANIZATION", 400)
    with store.connection() as c:
        row = store.admin_repo.insert_org_node(c, p.tenant_id, parent_id, name, kind)
        store.admin_repo.invalidate_authorization(c, p.tenant_id)
        store.access.audit(c, p, "新增组织", row["id"], system=True)
    return row


_ALLOWED_ORG_CHANGE_FIELDS = frozenset({"name", "parent_id", "active"})


def request_organization_change(
    store: Any, p: Principal, node_id: str, changes: dict[str, Any]
) -> dict:
    """发起非公司根节点的组织调整审批申请。"""
    store.access.require_system(p)
    n = p.nodes.get(node_id)
    if not n or n["kind"] == "company":
        raise Denied("组织不存在或不能修改", "INVALID", 400)
    clean_changes = {
        k: val for k, val in changes.items() if k in _ALLOWED_ORG_CHANGE_FIELDS and val is not None
    }
    if not clean_changes:
        raise Denied("未提供有效的组织变更字段", "INVALID", 400)
    with store.connection() as c:
        return store.admin_repo.create_approval(
            c,
            p,
            "org",
            node_id,
            dict(**clean_changes, expected_version=n["version"]),
            p.root,
        )


def list_visible_users(store: Any, p: Principal) -> list[dict[str, Any]]:
    """按管理权限范围列出租户下可见用户及组织任职。"""
    if not (is_system_admin(p.role_level) or p.superuser or p.leader):
        return [p.public()]
    with store.connection() as c:
        rows = store.admin_repo.list_users_in_tenant(c, p.tenant_id)
        visible = []
        for u in rows:
            membership = store.admin_repo.list_user_memberships(c, p.tenant_id, u["id"])
            if (
                is_system_admin(p.role_level)
                or p.superuser
                or any(p.manages(m["node_id"]) for m in membership)
            ):
                visible.append(dict(**public_user(u), memberships=membership))
        return visible


def create_user(
    store: Any, p: Principal, *, username: str, password: str, display_name: str
) -> dict[str, Any]:
    """创建待分配组织权限的企业新账号。"""
    store.access.require_system(p)
    norm_username = username.strip().casefold()
    if not re.fullmatch(r"[\w.-]{3,64}", norm_username):
        raise Denied("账号须为 3–64 位字母、数字、中文或 ._-", "INVALID_ACCOUNT", 400)
    cfg = load_config()
    with store.connection() as c:
        if store.admin_repo.user_exists_by_username(c, p.tenant_id, norm_username):
            raise Denied("账号已存在", "CONFLICT", 409)
        row = store.admin_repo.insert_user(
            c,
            tenant_id=p.tenant_id,
            username=norm_username,
            display_name=display_name.strip() or norm_username,
            password_hash=hash_password(password, cfg.mode),
            must_change=cfg.mode == "production",
        )
        store.access.audit(c, p, "创建待分配账号", row["id"], system=True)
    return public_user(row)


def request_user_change(
    store: Any, p: Principal, target_user_id: str, payload: dict[str, Any]
) -> dict:
    """发起账号信息、启停状态或重置口令审批申请。"""
    store.access.require_system(p)
    cfg = load_config()
    with store.connection() as c:
        u = store.admin_repo.get_user(c, p.tenant_id, target_user_id)
        if not u:
            raise Denied("账号不存在", "NOT_FOUND", 404)
        clean: dict[str, Any] = {
            k: v
            for k, v in payload.items()
            if k in ("active", "display_name", "system_admin") and v is not None
        }
        if payload.get("new_password"):
            clean["password_hash"] = hash_password(payload["new_password"], cfg.mode)
        clean["expected_version"] = u["version"]
        return store.admin_repo.create_approval(c, p, "user", target_user_id, clean, p.root, "boss")


def request_membership_change(
    store: Any,
    p: Principal,
    target_user_id: str,
    *,
    node_id: str,
    role: str,
    remove: bool = False,
) -> dict:
    """发起组织角色授予或解除审批申请。"""
    store.access.require_system(p)
    with store.connection() as c:
        u = store.admin_repo.get_user(c, p.tenant_id, target_user_id)
        n = p.nodes.get(node_id)
        if not u or not n or role not in ("employee", "leader", "boss"):
            raise Denied("人员或组织无效", "INVALID", 400)
        if role == "boss" and n["kind"] != "company":
            raise Denied("老板身份只能绑定公司", "INVALID", 400)
        required = (
            "boss"
            if role != "employee" or target_user_id == p.id or n["kind"] == "company"
            else "leader"
        )
        return store.admin_repo.create_approval(
            c,
            p,
            "membership",
            target_user_id,
            {"node_id": node_id, "role": role, "remove": remove, "expected_version": u["version"]},
            node_id,
            required,
        )


def _ensure_last_governance_holder(
    store: Any,
    conn: Any,
    tenant_id: str,
    user_id: str,
    *,
    remove_role: str | None = None,
    disable: bool = False,
    remove_admin: bool = False,
) -> None:
    """兜底校验：禁止停用或移除租户下最后一位老板或系统管理员。"""
    if disable or remove_role == "boss":
        bosses = store.admin_repo.list_active_company_bosses(conn, tenant_id)
        if len(bosses) <= 1 and any(x["id"] == user_id for x in bosses):
            raise Denied("不能停用或移除最后一位老板", "LAST_OWNER", 409)
    if disable or remove_admin:
        admins = store.admin_repo.list_active_system_admins(conn, tenant_id)
        if len(admins) <= 1 and any(x["id"] == user_id for x in admins):
            raise Denied("不能停用或移除最后一位管理员", "LAST_ADMIN", 409)


def _format_user_label(user: dict[str, Any] | None) -> str:
    """将用户行格式化为「显示名（登录名）」形式，缺省时回退非空值。"""
    if not user:
        return ""
    name = str(user.get("display_name") or "").strip()
    username = str(user.get("username") or "").strip()
    if name and username and name != username:
        return f"{name}（{username}）"
    return name or username


def list_approvals_for_principal(store: Any, p: Principal) -> list[dict[str, Any]]:
    """列出当前用户有审批权、申请权或管理员可见的审批申请单，并解析人员与部门名称。"""
    kind_labels = {
        "membership": "组织任职",
        "user": "账号变更",
        "document_policy": "资料权限",
        "grant": "单文档授权",
        "publish": "资料发布",
        "org": "组织调整",
    }
    with store.connection() as c:
        users_by_id = {u["id"]: u for u in store.admin_repo.list_users_in_tenant(c, p.tenant_id)}
        nodes_by_id = {n["id"]: n for n in store.admin_repo.list_all_org_nodes(c, p.tenant_id)}
        result = []
        for a in store.admin_repo.list_approvals(c, p.tenant_id):
            responsible = p.superuser or (
                a["required_role"] == "leader"
                and p.manages(a["node_id"])
                and p.id != a["requested_by"]
            )
            if not (
                responsible
                or a["requested_by"] == p.id
                or (is_system_admin(p.role_level) and a["kind"] in ("membership", "user", "org"))
            ):
                continue
            title = ""
            if a["kind"] in ("document_policy", "grant", "publish"):
                d = store.document_repo.find_document_any(c, p.tenant_id, a["target_id"])
                title = d["title"] if d and store.access.can_read(c, p, d, True) else ""
            elif a["kind"] in ("membership", "user"):
                title = _format_user_label(users_by_id.get(a["target_id"]))
            elif a["kind"] == "org":
                node = nodes_by_id.get(a["target_id"])
                title = str(node["name"]) if node else ""
            payload = {k: v for k, v in a["payload"].items() if k != "password_hash"}
            if "password_hash" in a["payload"]:
                payload["reset_password"] = True
            target_user_id = payload.get("user_id")
            if isinstance(target_user_id, str) and target_user_id:
                target_label = _format_user_label(users_by_id.get(target_user_id))
                if target_label:
                    payload["target_user_name"] = target_label
            payload_node_id = payload.get("node_id")
            if isinstance(payload_node_id, str) and payload_node_id:
                node = nodes_by_id.get(payload_node_id)
                if node and node.get("name"):
                    payload["node_name"] = str(node["name"])
            requester = users_by_id.get(a["requested_by"]) or {}
            decider = users_by_id.get(a.get("decided_by")) or {}
            result.append(
                dict(
                    **{
                        k: a[k]
                        for k in (
                            "id",
                            "kind",
                            "target_id",
                            "requested_by",
                            "required_role",
                            "state",
                            "created_at",
                            "comment",
                        )
                    },
                    requested_by_name=str(requester.get("display_name") or ""),
                    requested_by_username=str(requester.get("username") or ""),
                    decided_by_name=str(decider.get("display_name") or ""),
                    decided_by_username=str(decider.get("username") or ""),
                    label=kind_labels.get(a["kind"], "业务申请"),
                    title=title,
                    can_decide=responsible,
                    payload=payload,
                )
            )
        return result


def _approve_membership_or_user(
    store: Any,
    conn: Any,
    p: Principal,
    approval: dict[str, Any],
    *,
    is_prod: bool,
) -> None:
    """校验乐观锁并在事务内应用组织任职或账号变更审批。"""
    v = approval["payload"]
    kind = approval["kind"]
    u = store.admin_repo.get_user(conn, p.tenant_id, approval["target_id"], for_update=True)
    if not u or u["version"] != v["expected_version"]:
        raise Denied("人员状态已变化，请重新申请", "STALE", 409)
    if kind == "membership":
        if v["role"] != "employee" and not p.superuser:
            raise Denied()
        if v["remove"]:
            _ensure_last_governance_holder(store, conn, p.tenant_id, u["id"], remove_role=v["role"])
        store.admin_repo.upsert_or_delete_membership(
            conn, p.tenant_id, u["id"], v["node_id"], v["role"], remove=bool(v["remove"])
        )
    else:
        _ensure_last_governance_holder(
            store,
            conn,
            p.tenant_id,
            u["id"],
            disable=v.get("active") is False,
            remove_admin=v.get("system_admin") is False,
        )
        store.admin_repo.update_user_fields(conn, p.tenant_id, u["id"], v, is_production=is_prod)
    store.admin_repo.invalidate_authorization(conn, p.tenant_id, u["id"])


def _approve_document_action(
    store: Any,
    conn: Any,
    p: Principal,
    approval: dict[str, Any],
) -> tuple[str, list[dict[str, Any]] | None]:
    """在事务内执行文档发布、单文档授权或策略变更，返回 (doc_id, 待同步 ES 切片列表)。"""
    v = approval["payload"]
    kind = approval["kind"]
    d = store.access.get_document(conn, p, approval["target_id"])
    store.document_repo.lock_document(conn, d["id"])
    d = store.access.get_document(conn, p, d["id"])
    if d["acl_version"] != v["expected_acl"] or d["current_version"] != v["expected_version"]:
        raise Denied("资料版本或权限已变化，请重新申请", "STALE", 409)
    index_rows: list[dict[str, Any]] | None = None
    es_outbox_id: int | None = None
    if kind == "publish":
        if not store.access.can_write(conn, p, d) or (
            not p.superuser and (d["level"] > 2 or approval["requested_by"] == p.id)
        ):
            raise Denied("需要另一位负责人审核发布")
        if d["state"] != "review" or not store.document_repo.has_version_chunks(
            conn, d["id"], d["current_version"]
        ):
            raise Denied("资料尚未完成解析", "NOT_READY", 409)
        store.document_repo.publish_document_state(conn, d["id"])
        es_outbox_id = store.document_repo.enqueue_es_outbox(
            conn, p.tenant_id, d["id"], int(d["current_version"]), "upsert"
        )
        if store.es_index.available():
            index_rows = store.document_repo.list_version_chunks_for_index(
                conn, d["id"], d["current_version"]
            )
    elif kind == "grant":
        if not p.superuser:
            raise Denied()
        target = store.admin_repo.get_user(conn, p.tenant_id, v["user_id"], active_only=True)
        if not target:
            raise Denied("授权人员已失效", "STALE", 409)
        store.document_repo.upsert_or_revoke_grant(
            conn,
            tenant_id=p.tenant_id,
            doc_id=d["id"],
            target_user_id=target["id"],
            granted_by=p.id,
            payload=v,
        )
    else:
        if not p.superuser:
            raise Denied()
        store.document_repo.update_document_policy_fields(conn, d["id"], v)
    store.admin_repo.invalidate_authorization(conn, p.tenant_id)
    return d["id"], index_rows, es_outbox_id


def _approve_org_action(store: Any, conn: Any, p: Principal, approval: dict[str, Any]) -> None:
    """在事务内校验组织层级与循环引用并更新组织节点。"""
    v = approval["payload"]
    if not p.superuser:
        raise Denied()
    n = store.admin_repo.get_org_node_for_update(conn, p.tenant_id, approval["target_id"])
    if not n or n["version"] != v["expected_version"]:
        raise Denied("组织状态已变化", "STALE", 409)
    parent = v.get("parent_id", n["parent_id"])
    if parent and (parent not in p.nodes or p.covers(n["id"], parent)):
        raise Denied("组织不能形成循环", "INVALID", 400)
    if n["kind"] == "company":
        raise Denied("公司根节点不能移动或停用", "INVALID", 400)
    parent_node = p.nodes.get(parent)
    if (
        not parent_node
        or (n["kind"] == "department" and parent_node["kind"] != "company")
        or (n["kind"] == "team" and parent_node["kind"] != "department")
    ):
        raise Denied("部门必须属于公司，小组必须属于部门", "INVALID", 400)
    if v.get("active") is False and store.admin_repo.has_active_child_org(conn, n["id"]):
        raise Denied("请先处理下级组织", "CONFLICT", 409)
    store.admin_repo.update_org_node(
        conn, n["id"], v.get("name", n["name"]), parent, v.get("active", n["active"])
    )
    for uid in store.admin_repo.list_distinct_member_user_ids(conn, p.tenant_id):
        store.admin_repo.invalidate_authorization(conn, p.tenant_id, uid)


def decide_approval(
    store: Any, p: Principal, aid: str, *, approve: bool, comment: str
) -> dict[str, str]:
    """在单事务中校验并发乐观锁与权限后执行审批落库，提交后再同步 ES 与语义缓存。"""
    is_prod = load_config().mode == "production"
    invalidated_doc_id: str | None = None
    index_rows: list[dict[str, Any]] | None = None
    es_outbox_id: int | None = None
    with store.connection() as c:
        a = store.admin_repo.get_approval_for_update(c, p.tenant_id, aid)
        if not a:
            raise Denied("申请不存在", "NOT_FOUND", 404)
        if a["state"] != "pending":
            raise Denied("申请已经处理", "CONFLICT", 409)
        if not p.superuser and (
            a["required_role"] == "boss" or not p.manages(a["node_id"]) or p.id == a["requested_by"]
        ):
            raise Denied("此申请需要对应业务负责人审批")
        kind = a["kind"]
        if approve:
            if kind in ("membership", "user"):
                _approve_membership_or_user(store, c, p, a, is_prod=is_prod)
            elif kind in ("document_policy", "grant", "publish"):
                invalidated_doc_id, index_rows, es_outbox_id = _approve_document_action(
                    store, c, p, a
                )
            elif kind == "org":
                _approve_org_action(store, c, p, a)
            else:
                raise Denied("申请类型不支持", "INVALID", 400)
        store.admin_repo.finalize_approval(c, aid, approve, p.id, comment)
        store.access.audit(
            c,
            p,
            "批准申请" if approve else "拒绝申请",
            a["target_id"],
            a["node_id"],
            system=kind in ("membership", "user", "org"),
            detail={"kind": kind, "decision": "approved" if approve else "rejected"},
        )
    if invalidated_doc_id is not None:
        try:
            store.semantic_cache().invalidate(p.tenant_id, document_id=invalidated_doc_id)
        except Exception as exc:
            _LOG.warning("审批后清理语义缓存失败 (%s): %s", invalidated_doc_id, exc)
        if index_rows is not None:
            try:
                store.es_index.delete_chunks(invalidated_doc_id, tenant_id=p.tenant_id)
                store.es_index.index_chunks(index_rows)
            except Exception as exc:
                _LOG.warning("ES 发布索引同步失败 (%s): %s", type(exc).__name__, exc)
            else:
                if es_outbox_id is not None:
                    with store.connection() as c:
                        store.document_repo.mark_es_outbox_done(c, es_outbox_id)
    return {"message": "申请已批准" if approve else "申请已拒绝"}


def get_system_status(store: Any, p: Principal) -> dict[str, Any]:
    """系统管理员/老板查看数据库、Worker、模型与业务接口可用状态。"""
    store.access.require_system(p)
    with store.connection() as c:
        counts = store.job_repo.count_jobs_by_state(c, p.tenant_id)
        workers = store.job_repo.count_active_workers(c)
    s = get_settings()
    return {
        "database": True,
        "worker_available": workers > 0,
        "counts": counts,
        "model_configured": s.has_llm,
        "business_configured": bool(s.business_api_url and s.business_api_token),
        "semantic_retrieval": store.embedding.available(),
        "mode": load_config().mode,
    }


def get_health_status(
    store: Any,
) -> dict[str, Any]:
    """检查数据库连通性、在线 Worker 数与带短超时缓存的嵌入服务状态。"""
    with store.connection() as c:
        store.admin_repo.find_tenant_by_code(c, load_config().tenant_code)
        active_workers = int(store.job_repo.count_active_workers(c))
        running_jobs = int(store.job_repo.count_running_workers(c))
    embedding_ok = bool(store.embedding.available())
    degraded = (not embedding_ok) or active_workers == 0
    return {
        "status": "ok",
        "version": APP_VERSION,
        "message": "服务降级运行" if degraded else "服务正常",
        "degraded": degraded,
        "active_workers": active_workers,
        "running_jobs": running_jobs,
        "dependencies": {
            "database": True,
            "embedding": embedding_ok,
        },
    }


def list_audit_events_for_principal(store: Any, p: Principal) -> list[dict[str, Any]]:
    """按角色密级与组织管理范围过滤安全审计日志。"""
    if not (is_system_admin(p.role_level) or p.superuser or p.leader):
        raise Denied()
    with store.connection() as c:
        rows = store.admin_repo.list_audit_events(c, p.tenant_id)
        return [
            r
            for r in rows
            if (r["system"] and (is_system_admin(p.role_level) or p.superuser))
            or (not r["system"] and p.grade(r["node_id"]) >= r["level"] and p.manages(r["node_id"]))
        ]
