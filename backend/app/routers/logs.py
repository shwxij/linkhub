# 日志路由：操作日志 + 登录日志 + 解析记录（只读，筛选分页详情）
# 数据隔离：普通用户仅能查看自己的日志；超级管理员可查看全部。
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session as SASession

from ..deps import get_current_user, get_db
from ..models import LoginLog, OpLog, ParseRecord, User
from ..services import ok

router = APIRouter(prefix="/api/logs", tags=["logs"])


def _is_admin(user: User) -> bool:
    return user.role.code == "super_admin"


@router.get("/ops")
def op_logs(
    module: str = "",
    action: str = "",
    result: str = "",
    q: str = "",
    start: str = "",
    end: str = "",
    page: int = 1,
    page_size: int = 10,
    user: User = Depends(get_current_user),
    db: SASession = Depends(get_db),
):
    import datetime as dt

    page, page_size = max(1, page), min(100, max(1, page_size))
    cond = []
    if not _is_admin(user):
        cond.append(OpLog.user_id == user.id)
    if module:
        cond.append(OpLog.module == module)
    if action:
        cond.append(OpLog.action == action)
    if result:
        cond.append(OpLog.result == result)
    if q:
        cond.append((OpLog.username.contains(q)) | (OpLog.object.contains(q)) | (OpLog.detail.contains(q)))
    if start:
        cond.append(OpLog.time >= dt.datetime.fromisoformat(start))
    if end:
        cond.append(OpLog.time <= dt.datetime.fromisoformat(end))
    base = select(OpLog).where(*cond) if cond else select(OpLog)
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.scalars(base.order_by(OpLog.time.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return ok(
        {
            "total": total,
            "items": [
                {
                    "id": r.id,
                    "time": r.time.isoformat(),
                    "username": r.username,
                    "ip": r.ip,
                    "user_agent": r.user_agent,
                    "module": r.module,
                    "action": r.action,
                    "object": r.object,
                    "result": r.result,
                    "detail": r.detail,
                }
                for r in rows
            ],
        }
    )


@router.get("/ops/modules")
def op_modules(user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    stmt = select(OpLog.module).distinct()
    if not _is_admin(user):
        stmt = stmt.where(OpLog.user_id == user.id)
    rows = db.scalars(stmt).all()
    return ok(sorted(r for r in rows if r))


@router.get("/login")
def login_logs(
    username: str = "",
    success: str = "",
    start: str = "",
    end: str = "",
    page: int = 1,
    page_size: int = 10,
    user: User = Depends(get_current_user),
    db: SASession = Depends(get_db),
):
    import datetime as dt

    page, page_size = max(1, page), min(100, max(1, page_size))
    cond = []
    if not _is_admin(user):
        # 登录日志按用户名归属（表结构如此）；普通用户仅能查看自己的登录记录
        cond.append(LoginLog.username == user.username)
    if username:
        cond.append(LoginLog.username.contains(username))
    if success in ("true", "false"):
        cond.append(LoginLog.success == (success == "true"))
    if start:
        cond.append(LoginLog.time >= dt.datetime.fromisoformat(start))
    if end:
        cond.append(LoginLog.time <= dt.datetime.fromisoformat(end))
    base = select(LoginLog).where(*cond) if cond else select(LoginLog)
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.scalars(base.order_by(LoginLog.time.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return ok(
        {
            "total": total,
            "items": [
                {
                    "id": r.id,
                    "time": r.time.isoformat(),
                    "username": r.username,
                    "success": r.success,
                    "ip": r.ip,
                    "user_agent": r.user_agent,
                    "message": r.message,
                }
                for r in rows
            ],
        }
    )


@router.get("/parses")
def parse_records(
    source_type: str = "",
    q: str = "",
    start: str = "",
    end: str = "",
    page: int = 1,
    page_size: int = 10,
    user: User = Depends(get_current_user),
    db: SASession = Depends(get_db),
):
    """解析记录（只读）：按来源类型、关键字、时间筛选分页，供页面展示与导出一致性校验。普通用户仅本人记录。"""
    import datetime as dt

    page, page_size = max(1, page), min(100, max(1, page_size))
    cond = []
    if not _is_admin(user):
        cond.append(ParseRecord.created_by == user.id)
    if source_type:
        cond.append(ParseRecord.source_type == source_type)
    if q:
        cond.append((ParseRecord.raw_input.contains(q)) | (ParseRecord.id.contains(q)))
    if start:
        cond.append(ParseRecord.created_at >= dt.datetime.fromisoformat(start))
    if end:
        cond.append(ParseRecord.created_at <= dt.datetime.fromisoformat(end))
    base = select(ParseRecord).where(*cond) if cond else select(ParseRecord)
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.scalars(base.order_by(ParseRecord.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return ok(
        {
            "total": total,
            "items": [
                {
                    "id": r.id,
                    "time": r.created_at.isoformat(),
                    "source_type": r.source_type,
                    "raw_input": r.raw_input,
                    "links_found": r.links_found,
                    "links_valid": r.links_valid,
                    "links_unknown": r.links_unknown,
                    "result": r.result,
                    "username": r.creator.username if r.creator else "-",
                }
                for r in rows
            ],
        }
    )
