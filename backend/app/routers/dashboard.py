# 仪表盘：统计卡片 + 图表数据 + 最近列表
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session as SASession

from ..config import DOWNLOAD_DIR
from ..deps import get_current_user, get_db
from ..models import FileItem, OpLog, ParseRecord, Task, User
from ..scheduler import disk_free_bytes, get_settings
from ..services import ok

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("")
def dashboard(user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    is_admin = user.role.code == "super_admin"
    scope = [] if is_admin else [Task.created_by == user.id]

    def _count(*cond):
        c = list(scope) + list(cond)
        return db.scalar(select(func.count(Task.id)).where(*c)) or 0

    total = _count()
    downloading = _count(Task.status == "downloading")
    completed = _count(Task.status == "completed")
    failed = _count(Task.status == "failed")
    active = _count(Task.status.in_(["queued", "downloading", "paused"]))
    # 存储占用
    fcond = [] if is_admin else [FileItem.created_by == user.id]
    usage = db.scalar(select(func.sum(FileItem.size)).where(*fcond)) or 0

    # 近 7 天趋势
    days = []
    today = dt.datetime.now(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    for i in range(6, -1, -1):
        d = today - dt.timedelta(days=i)
        d2 = d + dt.timedelta(days=1)
        cnt = db.scalar(select(func.count(Task.id)).where(*scope, Task.created_at >= d, Task.created_at < d2)) or 0
        ok_cnt = db.scalar(select(func.count(Task.id)).where(*scope, Task.created_at >= d, Task.created_at < d2, Task.status == "completed")) or 0
        days.append({"date": d.strftime("%m-%d"), "total": cnt, "completed": ok_cnt})

    # 来源占比
    src = db.execute(select(Task.source_type, func.count(Task.id)).where(*scope).group_by(Task.source_type)).all()

    # 成功率（分母为 0 处理）
    finished = completed + failed
    success_rate = round(completed / finished * 100, 1) if finished > 0 else None

    # 最近任务
    recent_tasks = db.scalars(select(Task).where(*scope).order_by(Task.created_at.desc()).limit(8) if scope else select(Task).order_by(Task.created_at.desc()).limit(8)).all()
    # 最近解析
    pcond = [] if is_admin else [ParseRecord.created_by == user.id]
    recent_parses = db.scalars(select(ParseRecord).where(*pcond).order_by(ParseRecord.created_at.desc()).limit(8) if pcond else select(ParseRecord).order_by(ParseRecord.created_at.desc()).limit(8)).all()
    # 最近操作（仅管理员可见全部）
    if is_admin:
        recent_ops = db.scalars(select(OpLog).order_by(OpLog.time.desc()).limit(8)).all()
    else:
        recent_ops = db.scalars(select(OpLog).where(OpLog.user_id == user.id).order_by(OpLog.time.desc()).limit(8)).all()

    root = get_settings().get("download_root") or str(DOWNLOAD_DIR)
    return ok(
        {
            "cards": {
                "total": total,
                "downloading": downloading,
                "completed": completed,
                "failed": failed,
                "active": active,
                "usage": usage,
                "disk_free": disk_free_bytes(root),
            },
            "trend_7d": days,
            "source_dist": [{"source": s or "other", "count": c} for s, c in src],
            "success_rate": success_rate,
            "recent_tasks": [
                {"task_no": t.task_no, "title": t.title or t.source_url[:60], "source_type": t.source_type, "status": t.status, "created_at": t.created_at.isoformat()} for t in recent_tasks
            ],
            "recent_parses": [
                {"source_type": p.source_type, "raw": (p.raw_input or "")[:60], "created_at": p.created_at.isoformat()} for p in recent_parses
            ],
            "recent_ops": [
                {"time": o.time.isoformat(), "username": o.username, "module": o.module, "action": o.action, "result": o.result} for o in recent_ops
            ],
        }
    )
