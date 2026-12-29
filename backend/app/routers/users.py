# 用户管理（仅超管）：新增/编辑/禁用/重置密码/分配角色/搜索分页
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as SASession

from ..deps import get_client_ip, get_client_ua, get_db, require_admin
from ..models import Role, User
from ..schemas import ResetPwdReq, UserCreateReq, UserUpdateReq
from ..security import hash_password
from ..services import ok, write_op_log

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("")
def list_users(
    q: str = "",
    page: int = 1,
    page_size: int = 10,
    request: Request = None,
    admin: User = Depends(require_admin),
    db: SASession = Depends(get_db),
):
    page = max(1, page)
    page_size = min(50, max(1, page_size))
    cond = []
    if q:
        cond.append(or_(User.username.contains(q), User.nickname.contains(q)))
    total = db.scalar(select(func.count(User.id)).where(*cond)) if cond else db.scalar(select(func.count(User.id)))
    rows = db.scalars(
        select(User).where(*cond).order_by(User.id).offset((page - 1) * page_size).limit(page_size)
        if cond
        else select(User).order_by(User.id).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return ok(
        {
            "total": total,
            "items": [
                {
                    "id": u.id,
                    "username": u.username,
                    "nickname": u.nickname,
                    "role": u.role.code,
                    "role_name": u.role.name,
                    "is_active": u.is_active,
                    "created_at": u.created_at.isoformat(),
                }
                for u in rows
            ],
        }
    )


def _valid_username(name: str) -> bool:
    return bool(re.match(r"^[a-zA-Z0-9_]{2,64}$", name))


@router.post("")
def create_user(req: UserCreateReq, request: Request, admin: User = Depends(require_admin), db: SASession = Depends(get_db)):
    if not _valid_username(req.username):
        raise HTTPException(400, "用户名仅限字母/数字/下划线，长度 2-64")
    role = db.scalar(select(Role).where(Role.code == req.role_code))
    if not role:
        raise HTTPException(400, f"角色不存在: {req.role_code}")
    if db.scalar(select(User).where(User.username == req.username)):
        raise HTTPException(400, "用户名已存在")
    u = User(username=req.username, password_hash=hash_password(req.password), nickname=req.nickname or req.username, role_id=role.id)
    db.add(u)
    db.commit()
    write_op_log(module="user", action="create", obj=req.username, user=admin, ip=get_client_ip(request), ua=get_client_ua(request), detail=f"创建用户，角色 {req.role_code}")
    return ok({"id": u.id}, msg="用户已创建")


@router.put("/{user_id}")
def update_user(user_id: int, req: UserUpdateReq, request: Request, admin: User = Depends(require_admin), db: SASession = Depends(get_db)):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "用户不存在")
    changes = []
    # 安全规则
    if req.is_active is False and u.id == admin.id:
        raise HTTPException(400, "不能禁用自己")
    if req.role_code is not None:
        role = db.scalar(select(Role).where(Role.code == req.role_code))
        if not role:
            raise HTTPException(400, "角色不存在")
        if u.role.code == "super_admin" and role.code != "super_admin":
            # 降级超管：检查是否最后一个
            _ensure_not_last_super_admin(db, u, "不能降级最后一个超级管理员")
        if u.id == admin.id and role.code != "super_admin":
            raise HTTPException(400, "不能降级自己的超管角色")
        u.role_id = role.id
        changes.append(f"角色 -> {role.code}")
    if req.is_active is not None:
        if not u.is_active and req.is_active is False:
            pass
        if u.role.code == "super_admin" and req.is_active is False:
            _ensure_not_last_super_admin(db, u, "不能禁用最后一个超级管理员")
        u.is_active = req.is_active
        changes.append(f"启用={req.is_active}")
    if req.nickname is not None:
        u.nickname = req.nickname
        changes.append("昵称更新")
    db.commit()
    write_op_log(module="user", action="update", obj=u.username, user=admin, ip=get_client_ip(request), ua=get_client_ua(request), detail="; ".join(changes))
    return ok(msg="用户已更新")


@router.delete("/{user_id}")
def delete_user(user_id: int, request: Request, admin: User = Depends(require_admin), db: SASession = Depends(get_db)):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "用户不存在")
    if u.id == admin.id:
        raise HTTPException(400, "不能删除自己")
    if u.role.code == "super_admin":
        _ensure_not_last_super_admin(db, u, "不能删除最后一个超级管理员")
    # 逻辑删除：用户名加后缀防冲突，置为禁用
    u.is_active = False
    u.username = f"deleted_{u.id}_{u.username}"
    db.commit()
    write_op_log(module="user", action="delete", obj=u.username, user=admin, ip=get_client_ip(request), ua=get_client_ua(request), detail="删除用户（逻辑删除）")
    return ok(msg="用户已删除")


@router.put("/{user_id}/reset_password")
def reset_password(user_id: int, req: ResetPwdReq, request: Request, admin: User = Depends(require_admin), db: SASession = Depends(get_db)):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "用户不存在")
    u.password_hash = hash_password(req.new_password)
    db.commit()
    write_op_log(module="user", action="reset_password", obj=u.username, user=admin, ip=get_client_ip(request), ua=get_client_ua(request), detail="重置密码")
    return ok(msg="密码已重置")


def _ensure_not_last_super_admin(db: SASession, u: User, msg: str) -> None:
    role = db.scalar(select(Role).where(Role.code == "super_admin"))
    others = db.scalars(
        select(User).where(User.role_id == role.id, User.id != u.id, User.is_active == True)  # noqa: E712
    ).all()
    if not others:
        raise HTTPException(400, msg)
