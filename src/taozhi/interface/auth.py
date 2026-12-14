"""HTTP 会话认证、登录限流防爆破与双 Submit Cookie CSRF 防护。"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
from datetime import datetime, timedelta, timezone

from fastapi import Request

from taozhi.config import load_config
from taozhi.domain.errors import Denied
from taozhi.domain.interfaces.ports import get_services_store
from taozhi.domain.passwords import WEAK_PASSWORDS, hash_password, verify_password

_DUMMY_LOCK = threading.Lock()
_dummy: str | None = None
_WEAK_PASSWORDS_FOLDED = frozenset(w.strip().casefold() for w in WEAK_PASSWORDS)


def session_cookie_name() -> str:
    """按当前运行模式返回会话 Cookie 名称。"""
    return "ecom_session_" + load_config().mode


def csrf_cookie_name() -> str:
    """按当前运行模式返回 CSRF Cookie 名称。"""
    return "ecom_csrf_" + load_config().mode


def hash_token(s: str) -> str:
    """计算会话或 CSRF 令牌的 SHA-256 摘要。"""
    return hashlib.sha256(s.encode()).hexdigest()


def login(username: str, password: str, ip: str, tenant_code: str):
    """校验用户名口令、防御暴力破解并签发有界会话与 CSRF 令牌。"""
    global _dummy
    if _dummy is None:
        with _DUMMY_LOCK:
            if _dummy is None:
                _dummy = hash_password("dummy-password-for-timing", "production")
    keys = [
        "account:" + hash_token(tenant_code + ":" + username.casefold()),
        "ip:" + hash_token(ip),
    ]
    now = datetime.now(timezone.utc)
    store = get_services_store()
    with store.connection() as c:
        tenant = store.auth_repo.get_enabled_tenant(c, tenant_code)
        for key in keys:
            r = store.auth_repo.get_login_attempt(c, key)
            if r and r["locked_until"] and r["locked_until"] > now:
                raise Denied("尝试次数过多，请 10 分钟后再试", "LOGIN_LOCKED", 429)
        row = store.auth_repo.get_user_by_username(c, tenant["id"], username) if tenant else None
    ok = verify_password(password, row["password_hash"] if row else _dummy)
    if not row or not row["active"] or not ok:
        with store.connection() as c:
            store.auth_repo.record_failed_login_attempts(c, keys)
        raise Denied("账号或密码错误，或账号已停用", "LOGIN_FAILED", 401)
    with store.connection() as c:
        p = store.access.load_principal(c, row["id"])
        fresh = store.auth_repo.get_user_for_update(c, p.id)
        if (
            not fresh
            or fresh["password_hash"] != row["password_hash"]
            or fresh["version"] != p.version
        ):
            raise Denied("账号状态已变化，请重试", "LOGIN_FAILED", 401)
        cfg = load_config()
        if (
            cfg.mode == "production"
            and not (cfg.quick_login and cfg.quick_login_password)
            and password.strip().casefold() in _WEAK_PASSWORDS_FOLDED
        ):
            raise Denied(
                "正式环境禁止演示口令，请通过管理员申请重置", "DEMO_PASSWORD_FORBIDDEN", 403
            )
        sid, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        expires = now + timedelta(hours=2)
        store.auth_repo.create_session(
            c,
            session_hash=hash_token(sid),
            tenant_id=p.tenant_id,
            user_id=p.id,
            user_version=p.version,
            csrf_hash=hash_token(csrf),
            expires_at=expires,
            account_attempt_key=keys[0],
        )
        store.access.audit(c, p, "登录", system=True)
    return p, sid, csrf, expires


def identity(request: Request):
    """FastAPI 依赖项：校验登录会话 Cookie、权限代际与 CSRF 头。"""
    sid = request.cookies.get(session_cookie_name(), "")
    if not sid:
        raise Denied("请先登录", "LOGIN_REQUIRED", 401)
    store = get_services_store()
    with store.connection() as c:
        s = store.auth_repo.get_active_session(c, hash_token(sid))
        if not s:
            raise Denied("登录已失效，请重新登录", "SESSION_EXPIRED", 401)
        p = store.access.load_principal(c, s["user_id"])
        if p.tenant_id != s["tenant_id"] or p.version != s["user_version"]:
            raise Denied("账号权限已变化，请重新登录", "SESSION_CHANGED", 401)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            token = request.headers.get("x-csrf-token", "")
            origin = request.headers.get("origin")
            expected = str(request.base_url).rstrip("/")
            if (
                not token
                or not hmac.compare_digest(hash_token(token), s["csrf_hash"])
                or (origin and origin != expected)
            ):
                raise Denied("请求校验失败，请刷新页面重试", "CSRF_INVALID", 403)
        if p.must_change and request.url.path not in (
            "/api/auth/me",
            "/api/auth/password",
            "/api/auth/logout",
        ):
            raise Denied("请先修改初始密码", "PASSWORD_CHANGE_REQUIRED", 403)
        return p
