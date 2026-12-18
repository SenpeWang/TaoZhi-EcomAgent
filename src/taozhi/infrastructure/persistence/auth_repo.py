"""认证与会话持久化仓储：租户校验、登录限流计数、账号锁定与会话签发查询。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from taozhi.infrastructure.persistence.database import fetch_one


def get_enabled_tenant(conn: Any, tenant_code: str) -> dict | None:
    """按租户编码查询已启用的租户记录。"""
    return fetch_one(conn, "SELECT * FROM tenants WHERE code=%s AND enabled", (tenant_code,))


def get_login_attempt(conn: Any, key: str) -> dict | None:
    """读取指定账号或 IP 维度的登录失败计数行。"""
    return fetch_one(conn, "SELECT * FROM login_attempts WHERE key=%s", (key,))


def get_user_by_username(conn: Any, tenant_id: str, username: str) -> dict | None:
    """按租户与规范化用户名读取用户记录。"""
    return fetch_one(
        conn,
        "SELECT * FROM users WHERE tenant_id=%s AND username=%s",
        (tenant_id, username.strip().casefold()),
    )


def record_failed_login_attempts(conn: Any, keys: list[str]) -> None:
    """递增登录失败计数，并在达到阈值时锁定 10 分钟。"""
    for key in keys:
        cap = 5 if key.startswith("account:") else 30
        conn.execute(
            "INSERT INTO login_attempts(key,count,updated_at) VALUES(%s,1,now()) "
            "ON CONFLICT(key) DO UPDATE SET count=CASE WHEN login_attempts.updated_at<now()-interval '10 minutes' "
            "THEN 1 ELSE login_attempts.count+1 END,updated_at=now()",
            (key,),
        )
        conn.execute(
            "UPDATE login_attempts SET locked_until=CASE WHEN count>=%s THEN now()+interval '10 minutes' ELSE NULL END WHERE key=%s",
            (cap, key),
        )


def get_user_for_update(conn: Any, user_id: str) -> dict | None:
    """加行共享锁读取用户最新密码摘要与权限版本号，避免与任务外键引用互锁。"""
    return fetch_one(conn, "SELECT * FROM users WHERE id=%s FOR SHARE", (user_id,))


def create_session(
    conn: Any,
    *,
    session_hash: str,
    tenant_id: str,
    user_id: str,
    user_version: int,
    csrf_hash: str,
    expires_at: datetime,
    account_attempt_key: str,
) -> None:
    """持久化新会话并清除对应账号的失败计数。"""
    conn.execute(
        "INSERT INTO sessions(id,tenant_id,user_id,user_version,csrf_hash,expires_at) VALUES(%s,%s,%s,%s,%s,%s)",
        (session_hash, tenant_id, user_id, user_version, csrf_hash, expires_at),
    )
    conn.execute("DELETE FROM login_attempts WHERE key=%s", (account_attempt_key,))


def get_active_session(conn: Any, session_hash: str) -> dict | None:
    """按会话摘要读取未吊销且未过期的会话记录。"""
    return fetch_one(
        conn,
        "SELECT * FROM sessions WHERE id=%s AND NOT revoked AND expires_at>now()",
        (session_hash,),
    )
