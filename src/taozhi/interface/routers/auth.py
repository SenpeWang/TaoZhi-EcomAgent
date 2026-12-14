"""用户登录、退出与本人密码修改路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from taozhi.application.services import admin_service
from taozhi.config import load_config
from taozhi.domain.interfaces.ports import get_services_store
from taozhi.interface.auth import csrf_cookie_name, hash_token, identity, login, session_cookie_name
from taozhi.interface.schemas.auth import Login, Password

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login")
def signin(payload: Login, request: Request, response: Response):
    """校验身份并签发 HttpOnly 会话 Cookie 与 CSRF 令牌。"""
    p, sid, csrf, expires = login(
        payload.username,
        payload.password,
        request.client.host if request.client else "local",
        payload.tenant_code or load_config().tenant_code,
    )
    cookie_secure = load_config().cookie_secure
    response.set_cookie(
        session_cookie_name(),
        sid,
        httponly=True,
        secure=cookie_secure,
        samesite="strict",
        max_age=7200,
        path="/",
    )
    response.set_cookie(
        csrf_cookie_name(),
        csrf,
        httponly=False,
        secure=cookie_secure,
        samesite="strict",
        max_age=7200,
        path="/",
    )
    return {"user": p.public(), "csrf_token": csrf, "expires_at": expires, "message": "登录成功"}


@router.get("/me")
def me(p=Depends(identity), store=Depends(get_services_store)):
    """返回当前登录主体公开权限视图。"""
    return p.public()


@router.post("/logout")
def logout(
    request: Request, response: Response, p=Depends(identity), store=Depends(get_services_store)
):
    """吊销服务端会话并清除客户端 Cookie。"""
    session_cookie = session_cookie_name()
    result = admin_service.revoke_user_session(
        store, p, hash_token(request.cookies.get(session_cookie, ""))
    )
    cookie_secure = load_config().cookie_secure
    response.delete_cookie(
        session_cookie,
        path="/",
        httponly=True,
        secure=cookie_secure,
        samesite="strict",
    )
    response.delete_cookie(
        csrf_cookie_name(),
        path="/",
        httponly=False,
        secure=cookie_secure,
        samesite="strict",
    )
    return result


@router.post("/password")
def password(payload: Password, p=Depends(identity), store=Depends(get_services_store)):
    """修改当前登录用户本人密码。"""
    return admin_service.change_own_password(
        store, p, payload.current_password, payload.new_password
    )
