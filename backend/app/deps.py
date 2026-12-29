# FastAPI 依赖：登录态、权限、数据库会话
from __future__ import annotations

import datetime as dt

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session as SASession

from .config import SessionLocal
from .models import Role, Session, User
from .security import new_token

SESSION_TTL_HOURS = 24


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def get_client_ua(request: Request) -> str:
    return (request.headers.get("user-agent") or "")[:250]


def create_session(db: SASession, user: User, ua: str) -> str:
    token = new_token()
    db.add(Session(token=token, user_id=user.id, user_agent=ua, expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=SESSION_TTL_HOURS)))
    db.commit()
    return token


def destroy_session(db: SASession, token: str) -> None:
    obj = db.get(Session, token)
    if obj:
        db.delete(obj)
        db.commit()


def _extract_token(request: Request) -> str:
    """读取登录令牌：优先 X-Auth-Token（部分云网关会改写/占用 Authorization 头），其次 Authorization: Bearer。"""
    x = (request.headers.get("x-auth-token") or "").strip()
    if x:
        return x
    auth = request.headers.get("Authorization", "")
    return auth.removeprefix("Bearer ").strip()


def get_current_user(request: Request, db: SASession = Depends(get_db)) -> User:
    token = _extract_token(request)
    if not token:
        raise HTTPException(401, "未登录")
    sess = db.get(Session, token)
    if not sess:
        raise HTTPException(401, "登录已失效，请重新登录")
    if sess.expires_at.replace(tzinfo=dt.timezone.utc) < dt.datetime.now(dt.timezone.utc):
        db.delete(sess)
        db.commit()
        raise HTTPException(401, "登录已过期")
    user = db.get(User, sess.user_id)
    if not user or not user.is_active:
        raise HTTPException(401, "账号不可用")
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role.code != "super_admin":
        raise HTTPException(403, "需要超级管理员权限")
    return user


def get_token_from_request(request: Request) -> str:
    return _extract_token(request)
