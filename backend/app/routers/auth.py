# 认证路由：登录、登出、修改密码、个人信息
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session as SASession

from ..deps import (
    create_session,
    destroy_session,
    get_client_ip,
    get_client_ua,
    get_current_user,
    get_db,
    get_token_from_request,
)
from ..models import LoginLog, Role, User
from ..schemas import ChangePwdReq, LoginReq, ProfileReq, RegisterReq
from ..security import hash_password, verify_password
from ..services import ok, write_login_log, write_op_log

router = APIRouter(prefix="/api/auth", tags=["auth"])

USERNAME_RE = re.compile(r"^[a-zA-Z0-9_]{2,64}$")


def _validate_registration(username: str, password: str) -> None:
    if not USERNAME_RE.match(username or ""):
        raise HTTPException(400, "用户名仅限字母、数字、下划线，长度 2-64 位")
    if not password or len(password) < 8 or len(password) > 64:
        raise HTTPException(400, "密码长度需为 8-64 位")
    if any(ch.isspace() for ch in password):
        raise HTTPException(400, "密码不能包含空白字符")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise HTTPException(400, "密码需同时包含字母和数字")


@router.post("/register")
def register(req: RegisterReq, request: Request, db: SASession = Depends(get_db)):
    """自助注册普通用户账号，注册成功后自动登录（返回与登录一致的 token/user）。"""
    username = (req.username or "").strip()
    _validate_registration(username, req.password)
    if db.scalar(select(User).where(User.username == username)):
        raise HTTPException(400, "用户名已存在，请更换后重试")
    role = db.scalar(select(Role).where(Role.code == "user"))
    if role is None:
        raise HTTPException(500, "系统角色未初始化，请联系管理员")
    nickname = (req.nickname or "").strip() or username
    user = User(username=username, password_hash=hash_password(req.password), nickname=nickname[:64], role_id=role.id)
    db.add(user)
    db.commit()
    db.refresh(user)
    ip, ua = get_client_ip(request), get_client_ua(request)
    token = create_session(db, user, ua)
    write_login_log(username=username, success=True, ip=ip, ua=ua, message="注册成功并自动登录")
    write_op_log(module="auth", action="register", obj=username, user=user, ip=ip, ua=ua, detail="自助注册普通用户账号")
    return ok(
        {
            "token": token,
            "user": {
                "id": user.id,
                "username": user.username,
                "nickname": user.nickname,
                "role": user.role.code,
                "role_name": user.role.name,
            },
        },
        msg="注册成功",
    )


@router.post("/login")
def login(req: LoginReq, request: Request, db: SASession = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == req.username))
    ip, ua = get_client_ip(request), get_client_ua(request)
    if not user or not verify_password(req.password, user.password_hash):
        write_login_log(username=req.username, success=False, ip=ip, ua=ua, message="用户名或密码错误")
        raise HTTPException(401, "用户名或密码错误")
    if not user.is_active:
        write_login_log(username=req.username, success=False, ip=ip, ua=ua, message="账号已禁用")
        raise HTTPException(403, "账号已禁用，请联系管理员")
    token = create_session(db, user, ua)
    write_login_log(username=req.username, success=True, ip=ip, ua=ua, message="登录成功")
    return ok(
        {
            "token": token,
            "user": {
                "id": user.id,
                "username": user.username,
                "nickname": user.nickname,
                "role": user.role.code,
                "role_name": user.role.name,
            },
        }
    )


@router.post("/logout")
def logout(request: Request, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    token = get_token_from_request(request)
    destroy_session(db, token)
    write_op_log(module="auth", action="logout", obj=user.username, user=user, ip=get_client_ip(request), ua=get_client_ua(request))
    return ok(msg="已退出登录")


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return ok(
        {
            "id": user.id,
            "username": user.username,
            "nickname": user.nickname,
            "role": user.role.code,
            "role_name": user.role.name,
            "created_at": user.created_at.isoformat(),
        }
    )


@router.put("/password")
def change_password(
    req: ChangePwdReq,
    request: Request,
    user: User = Depends(get_current_user),
    db: SASession = Depends(get_db),
):
    from ..security import hash_password

    if not verify_password(req.old_password, user.password_hash):
        raise HTTPException(400, "原密码错误")
    db.get(User, user.id).password_hash = hash_password(req.new_password)
    db.commit()
    write_op_log(module="auth", action="change_password", obj=user.username, user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail="修改个人密码")
    return ok(msg="密码已修改，请重新登录")


@router.put("/profile")
def update_profile(
    req: ProfileReq,
    request: Request,
    user: User = Depends(get_current_user),
    db: SASession = Depends(get_db),
):
    if req.nickname is not None:
        u = db.get(User, user.id)
        old = u.nickname
        u.nickname = req.nickname
        db.commit()
        write_op_log(module="auth", action="update_profile", obj=user.username, user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail=f"昵称 {old} -> {req.nickname}")
    return ok(msg="个人信息已更新")
