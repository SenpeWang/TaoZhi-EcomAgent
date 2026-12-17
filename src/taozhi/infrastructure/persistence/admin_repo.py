"""租户、组织节点、账号、审批与审计日志仓储。"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Any

from taozhi.infrastructure.persistence.access_repo import audit
from taozhi.infrastructure.persistence.database import (
    as_jsonb,
    database_connection,
    fetch_all,
    fetch_one,
)
from taozhi.infrastructure.persistence.job_repo import generate_id


def invalidate_authorization(conn: Any, tenant_id: str, user_id: str | None = None) -> None:
    """递增租户/用户权限代际版本并吊销其现有会话。"""
    conn.execute("UPDATE tenants SET epoch=epoch+1 WHERE id=%s", (tenant_id,))
    if user_id:
        conn.execute(
            "UPDATE users SET version=version+1 WHERE tenant_id=%s AND id=%s", (tenant_id, user_id)
        )
        conn.execute(
            "UPDATE sessions SET revoked=true WHERE tenant_id=%s AND user_id=%s",
            (tenant_id, user_id),
        )


def create_approval(
    conn: Any,
    p: Any,
    kind: str,
    target_id: str,
    payload: dict,
    node_id: str,
    required_role: str = "boss",
) -> dict:
    """创建审批申请单并写入审计日志。"""
    row = fetch_one(
        conn,
        "INSERT INTO approvals(id,tenant_id,kind,target_id,payload,requested_by,node_id,required_role) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id,state",
        (
            generate_id("approval"),
            p.tenant_id,
            kind,
            target_id,
            as_jsonb(payload),
            p.id,
            node_id,
            required_role,
        ),
    )
    audit(
        conn,
        p,
        "提交权限或发布申请",
        target_id,
        node_id,
        system=kind in ("membership", "user", "org"),
        detail={"kind": kind},
    )
    return row


def find_tenant_by_code(conn: Any, tenant_code: str) -> dict | None:
    """按租户编码查询租户信息。"""
    return fetch_one(conn, "SELECT id, name FROM tenants WHERE code=%s", (tenant_code,))


def list_quick_login_rows(conn: Any, tenant_id: str) -> list[dict]:
    """查询用于快捷体验账号展示的现有正式在职账号清单。"""
    return fetch_all(
        conn,
        "SELECT u.username,u.display_name,u.system_admin,"
        "coalesce(string_agg(m.role,','),'') AS roles "
        "FROM users u LEFT JOIN memberships m ON m.user_id=u.id AND m.tenant_id=u.tenant_id AND m.active "
        "WHERE u.tenant_id=%s AND u.active AND u.username NOT LIKE %s ESCAPE '\\' "
        "GROUP BY u.id,u.username,u.display_name,u.system_admin ORDER BY u.username",
        (tenant_id, "syn\\_%"),
    )


def revoke_session(conn: Any, session_hash: str) -> None:
    """作废指定哈希对应的登录会话。"""
    conn.execute("UPDATE sessions SET revoked=true WHERE id=%s", (session_hash,))


def get_user(
    conn: Any, tenant_id: str, user_id: str, *, for_update: bool = False, active_only: bool = False
) -> dict | None:
    """读取租户下指定账号记录。"""
    extra = " AND active" if active_only else ""
    suffix = " FOR UPDATE" if for_update else ""
    return fetch_one(
        conn,
        f"SELECT * FROM users WHERE tenant_id=%s AND id=%s{extra}{suffix}",
        (tenant_id, user_id),
    )


def get_user_by_id_for_update(conn: Any, user_id: str) -> dict | None:
    """按主键加锁读取用户账号记录。"""
    return fetch_one(conn, "SELECT * FROM users WHERE id=%s FOR UPDATE", (user_id,))


def user_exists_by_username(conn: Any, tenant_id: str, username: str) -> bool:
    """检查用户名在租户内是否已被占用。"""
    return bool(
        fetch_one(
            conn, "SELECT id FROM users WHERE tenant_id=%s AND username=%s", (tenant_id, username)
        )
    )


def find_user_by_username(conn: Any, tenant_id: str, username: str) -> dict | None:
    """按租户与用户名查询账号记录。"""
    return fetch_one(
        conn, "SELECT id FROM users WHERE tenant_id=%s AND username=%s", (tenant_id, username)
    )


def insert_user(
    conn: Any,
    *,
    tenant_id: str,
    username: str,
    display_name: str,
    password_hash: str,
    must_change: bool,
) -> dict:
    """插入新用户并返回完整行。"""
    return fetch_one(
        conn,
        "INSERT INTO users(id,tenant_id,username,display_name,password_hash,must_change) VALUES(%s,%s,%s,%s,%s,%s) RETURNING *",
        (generate_id("user"), tenant_id, username, display_name, password_hash, must_change),
    )


def update_user_password(
    conn: Any, user_id: str, password_hash: str, *, must_change: bool = False
) -> None:
    """更新用户口令哈希并重置强制改密标记。"""
    conn.execute(
        "UPDATE users SET password_hash=%s,must_change=%s WHERE id=%s",
        (password_hash, must_change, user_id),
    )


def update_username_password(conn: Any, tenant_id: str, username: str, password_hash: str) -> None:
    """按用户名重置口令并清除强制改密标记。"""
    conn.execute(
        "UPDATE users SET password_hash=%s,must_change=false WHERE tenant_id=%s AND username=%s",
        (password_hash, tenant_id, username),
    )


def list_active_usernames(conn: Any, tenant_id: str) -> list[dict]:
    """按用户名排序列出租户内在职账号。"""
    return fetch_all(
        conn,
        "SELECT username FROM users WHERE tenant_id=%s AND active ORDER BY username",
        (tenant_id,),
    )


def update_user_fields(
    conn: Any, tenant_id: str, user_id: str, fields: dict[str, Any], *, is_production: bool
) -> None:
    """批量更新用户审批变更字段。"""
    for field in ("active", "display_name", "system_admin", "password_hash"):
        if field in fields:
            conn.execute(
                "UPDATE users SET " + field + "=%s WHERE tenant_id=%s AND id=%s",
                (fields[field], tenant_id, user_id),
            )
    if "password_hash" in fields:
        conn.execute("UPDATE users SET must_change=%s WHERE id=%s", (is_production, user_id))


def list_users_in_tenant(conn: Any, tenant_id: str) -> list[dict]:
    """列出租户内所有账号记录。"""
    return fetch_all(
        conn, "SELECT * FROM users WHERE tenant_id=%s ORDER BY created_at", (tenant_id,)
    )


def list_user_memberships(conn: Any, tenant_id: str, user_id: str) -> list[dict]:
    """读取用户当前生效的组织隶属关系（含部门名称）。"""
    return fetch_all(
        conn,
        "SELECT m.node_id, m.role, n.name FROM memberships m "
        "LEFT JOIN org_nodes n ON n.tenant_id=m.tenant_id AND n.id=m.node_id "
        "WHERE m.tenant_id=%s AND m.user_id=%s AND m.active",
        (tenant_id, user_id),
    )


def list_distinct_member_user_ids(conn: Any, tenant_id: str) -> list[str]:
    """列出租户内拥有组织关系的用户标识列表。"""
    rows = fetch_all(
        conn, "SELECT DISTINCT user_id FROM memberships WHERE tenant_id=%s", (tenant_id,)
    )
    return [str(r["user_id"]) for r in rows]


def upsert_or_delete_membership(
    conn: Any, tenant_id: str, user_id: str, node_id: str, role: str, *, remove: bool
) -> None:
    """授予或解除组织成员身份。"""
    if remove:
        conn.execute(
            "DELETE FROM memberships WHERE tenant_id=%s AND user_id=%s AND node_id=%s AND role=%s",
            (tenant_id, user_id, node_id, role),
        )
    else:
        conn.execute(
            "INSERT INTO memberships(tenant_id,user_id,node_id,role) VALUES(%s,%s,%s,%s) "
            "ON CONFLICT(user_id,node_id,role) DO UPDATE SET active=true",
            (tenant_id, user_id, node_id, role),
        )


def insert_membership(conn: Any, tenant_id: str, user_id: str, node_id: str, role: str) -> None:
    """为用户写入一条组织隶属关系（不覆盖既有记录）。"""
    conn.execute(
        "INSERT INTO memberships(tenant_id,user_id,node_id,role) VALUES(%s,%s,%s,%s)",
        (tenant_id, user_id, node_id, role),
    )


def clear_user_memberships(conn: Any, tenant_id: str, user_id: str) -> None:
    """清空用户在租户内的全部组织隶属关系。"""
    conn.execute("DELETE FROM memberships WHERE tenant_id=%s AND user_id=%s", (tenant_id, user_id))


def list_active_company_bosses(conn: Any, tenant_id: str) -> list[dict]:
    """加锁查询公司节点下活跃老板账号，防止并发删除最后一个所有者。"""
    return fetch_all(
        conn,
        "SELECT u.id FROM users u "
        "WHERE u.tenant_id=%s AND u.active AND EXISTS ("
        "SELECT 1 FROM memberships m JOIN org_nodes n ON n.id=m.node_id "
        "WHERE m.user_id=u.id AND m.tenant_id=u.tenant_id AND m.active AND m.role='boss' AND n.kind='company'"
        ") FOR UPDATE",
        (tenant_id,),
    )


def list_active_system_admins(conn: Any, tenant_id: str) -> list[dict]:
    """加锁查询在职系统管理员账号，防止并发停用最后一位管理员。"""
    return fetch_all(
        conn,
        "SELECT id FROM users WHERE tenant_id=%s AND active AND system_admin FOR UPDATE",
        (tenant_id,),
    )


def node_id(tenant: str, name: str) -> str:
    """按租户与节点名称生成稳定的组织节点标识。"""
    return "org_" + hashlib.sha256((tenant + ":" + name).encode()).hexdigest()[:24]


def find_org_node_by_kind(conn: Any, tenant_id: str, kind: str) -> dict | None:
    """按组织类型查询租户内按名称排序在前的组织节点。"""
    return fetch_one(
        conn,
        "SELECT id FROM org_nodes WHERE tenant_id=%s AND kind=%s ORDER BY name LIMIT 1",
        (tenant_id, kind),
    )


def update_provisioned_user(
    conn: Any,
    user_id: str,
    password_hash: str,
    display_name: str,
    system_admin: bool,
) -> None:
    """重置已存在账号的口令、显示名与系统管理员标记并激活账号。"""
    conn.execute(
        "UPDATE users SET password_hash=%s, display_name=%s, system_admin=%s, "
        "active=true, must_change=false WHERE id=%s",
        (password_hash, display_name, system_admin, user_id),
    )


def insert_provisioned_user(
    conn: Any,
    *,
    user_id: str,
    tenant_id: str,
    username: str,
    display_name: str,
    password_hash: str,
    system_admin: bool,
) -> None:
    """插入企业标准角色账号（系统管理员标记显式写入）。"""
    conn.execute(
        "INSERT INTO users(id,tenant_id,username,display_name,password_hash,"
        "system_admin,must_change) VALUES(%s,%s,%s,%s,%s,%s,false)",
        (user_id, tenant_id, username, display_name, password_hash, system_admin),
    )


def insert_org_node(conn: Any, tenant_id: str, parent_id: str, name: str, kind: str) -> dict:
    """创建新组织树节点。"""
    return fetch_one(
        conn,
        "INSERT INTO org_nodes(id,tenant_id,parent_id,name,kind) VALUES(%s,%s,%s,%s,%s) RETURNING *",
        (generate_id("org"), tenant_id, parent_id, name, kind),
    )


def get_org_node_for_update(conn: Any, tenant_id: str, node_id: str) -> dict | None:
    """加锁读取组织节点记录。"""
    return fetch_one(
        conn,
        "SELECT * FROM org_nodes WHERE tenant_id=%s AND id=%s FOR UPDATE",
        (tenant_id, node_id),
    )


def has_active_child_org(conn: Any, node_id: str) -> bool:
    """判断组织节点下是否存在活跃下级组织。"""
    return bool(
        fetch_one(conn, "SELECT id FROM org_nodes WHERE parent_id=%s AND active", (node_id,))
    )


def list_all_org_nodes(conn: Any, tenant_id: str) -> list[dict]:
    """列出租户内全部组织节点（含历史已停用节点），供审批列表解析名称。"""
    return fetch_all(
        conn,
        "SELECT id, name, kind, parent_id, active FROM org_nodes WHERE tenant_id=%s ORDER BY name",
        (tenant_id,),
    )


def update_org_node(
    conn: Any, node_id: str, name: str, parent_id: str | None, active: bool
) -> None:
    """更新组织节点名称、父节点与启用状态。"""
    conn.execute(
        "UPDATE org_nodes SET name=%s,parent_id=%s,active=%s,version=version+1 WHERE id=%s",
        (name, parent_id, active, node_id),
    )


def list_approvals(conn: Any, tenant_id: str) -> list[dict]:
    """按创建时间倒序列出待审及历史申请单。"""
    return fetch_all(
        conn,
        "SELECT * FROM approvals WHERE tenant_id=%s ORDER BY created_at DESC LIMIT 500",
        (tenant_id,),
    )


def get_approval_for_update(conn: Any, tenant_id: str, aid: str) -> dict | None:
    """加锁读取审批申请单。"""
    return fetch_one(
        conn, "SELECT * FROM approvals WHERE tenant_id=%s AND id=%s FOR UPDATE", (tenant_id, aid)
    )


def finalize_approval(conn: Any, aid: str, approve: bool, decided_by: str, comment: str) -> None:
    """落库审批决断结果。"""
    conn.execute(
        "UPDATE approvals SET state=%s,decided_by=%s,comment=%s,decided_at=now() WHERE id=%s",
        ("approved" if approve else "rejected", decided_by, comment[:1000], aid),
    )


def list_audit_events(conn: Any, tenant_id: str) -> list[dict]:
    """按主键倒序查询租户审计事件流水，并关联操作人显示名与登录名。"""
    return fetch_all(
        conn,
        "SELECT a.*, u.display_name AS actor_name, u.username AS actor_username "
        "FROM audit_events a "
        "LEFT JOIN users u ON (u.tenant_id, u.id) = (a.tenant_id, a.actor_id) "
        "WHERE a.tenant_id=%s ORDER BY a.id DESC LIMIT 500",
        (tenant_id,),
    )


def insert_system_audit_event(
    conn: Any, tenant_id: str, actor_id: str, action: str, target_id: str
) -> None:
    """写入一条系统级审计事件。"""
    conn.execute(
        "INSERT INTO audit_events(tenant_id,actor_id,action,target_id,system) VALUES(%s,%s,%s,%s,true)",
        (tenant_id, actor_id, action, target_id),
    )


def list_all_tenants(conn: Any) -> list[dict]:
    """列出全部租户记录，供老板账号巡检使用。"""
    return fetch_all(conn, "SELECT * FROM tenants")


def has_active_boss(conn: Any, tenant_id: str) -> bool:
    """判断租户是否已有在职老板账号。"""
    return bool(
        fetch_one(
            conn,
            "SELECT m.user_id FROM memberships m JOIN users u ON u.id=m.user_id "
            "WHERE m.tenant_id=%s AND m.role='boss' AND m.active AND u.active",
            (tenant_id,),
        )
    )


def _pick_org_node(conn: Any, tenant_id: str, kind: str) -> str:
    """按组织类型挑选一个真实节点，缺失时抛出查找错误。"""
    row = find_org_node_by_kind(conn, tenant_id, kind)
    if not row:
        raise LookupError(f"未找到 kind={kind} 的组织节点，请先初始化企业租户与组织架构")
    return row["id"]


def provision_standard_accounts(
    tenant_code: str,
    blueprint: list[tuple[str, str, str, str, bool]],
    *,
    reset: bool,
    password_factory: Callable[[], str],
    hasher: Callable[[str], str],
) -> list[dict] | None:
    """在真实企业租户内创建或补齐标准角色账号，返回按执行顺序排列的事件列表。

    Args:
        tenant_code: 目标企业租户编码。
        blueprint: (用户名, 显示名, 角色, 组织节点类型, 是否系统管理员) 蓝图。
        reset: 已存在账号是否重置口令。
        password_factory: 生成新口令的回调。
        hasher: 口令哈希回调。

    Returns:
        事件列表，元素为跳过（action=skip）或写入（action=write）记录；租户不存在时返回 None。

    Raises:
        LookupError: 蓝图所需的组织节点缺失。
    """
    events: list[dict] = []
    with database_connection() as conn:
        tenant = find_tenant_by_code(conn, tenant_code)
        if tenant is None:
            return None
        tenant_id = tenant["id"]
        nodes = {kind: _pick_org_node(conn, tenant_id, kind) for kind in ("company", "team")}
        for username, display, role, kind, is_admin in blueprint:
            existing = find_user_by_username(conn, tenant_id, username)
            if existing and not reset:
                events.append({"action": "skip", "username": username})
                continue
            password = password_factory()
            hashed = hasher(password)
            user_id = existing["id"] if existing else generate_id("user")
            if existing:
                update_provisioned_user(conn, user_id, hashed, display, is_admin)
            else:
                insert_provisioned_user(
                    conn,
                    user_id=user_id,
                    tenant_id=tenant_id,
                    username=username,
                    display_name=display,
                    password_hash=hashed,
                    system_admin=is_admin,
                )
            if role == "admin":
                clear_user_memberships(conn, tenant_id, user_id)
            else:
                upsert_or_delete_membership(
                    conn, tenant_id, user_id, nodes[kind], role, remove=False
                )
            events.append(
                {
                    "action": "write",
                    "username": username,
                    "password": password,
                    "display_name": display,
                    "role": role,
                }
            )
    return events


def reset_tenant_passwords(tenant_code: str, password_hash: str) -> list[str] | None:
    """把租户全部在职账号口令统一重置并清除强制改密标记。

    Args:
        tenant_code: 目标企业租户编码。
        password_hash: 新的口令哈希。

    Returns:
        被重置的用户名清单；租户不存在时返回 None。
    """
    with database_connection() as conn:
        tenant = find_tenant_by_code(conn, tenant_code)
        if tenant is None:
            return None
        usernames = [row["username"] for row in list_active_usernames(conn, tenant["id"])]
        for username in usernames:
            update_username_password(conn, tenant["id"], username, password_hash)
        return usernames


def bootstrap_missing_owners(
    credential_factory: Callable[[], tuple[str, str]],
    record: Callable[[dict], None] | None = None,
) -> list[dict]:
    """为缺少老板账号的租户创建 owner 账号，返回已创建的凭据信息列表。

    Args:
        credential_factory: 生成 (明文口令, 口令哈希) 的回调。
        record: 每创建一个老板账号后在事务内回调的落盘函数；抛错时整体回滚。

    Returns:
        每项含 tenant_code、password 与 user_id 的凭据信息列表。
    """
    created: list[dict] = []
    with database_connection() as conn:
        for tenant in list_all_tenants(conn):
            if has_active_boss(conn, tenant["id"]):
                continue
            password, password_hash = credential_factory()
            user = insert_user(
                conn,
                tenant_id=tenant["id"],
                username="owner",
                display_name="公司老板",
                password_hash=password_hash,
                must_change=True,
            )
            insert_membership(conn, tenant["id"], user["id"], node_id(tenant["id"], "公司"), "boss")
            item = {"tenant_code": tenant["code"], "password": password, "user_id": user["id"]}
            if record is not None:
                record(item)
            insert_system_audit_event(
                conn, tenant["id"], user["id"], "受保护工具初始化老板身份", user["id"]
            )
            created.append(item)
    return created
