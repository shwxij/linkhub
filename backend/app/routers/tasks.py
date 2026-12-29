# 任务中心路由：列表/详情/操作（暂停/继续/取消/重试/删除）/SSE 进度
from __future__ import annotations

import asyncio
import json
import queue

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import delete as sa_delete
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as SASession

from ..deps import get_client_ip, get_client_ua, get_current_user, get_db
from ..models import FileItem, Task, TaskFile, User
from ..scheduler import _eta_seconds, _task_files_for, cancel_task, pause_task, resume_task, retry_task
from ..services import ok, write_op_log
from ..security import resolve_safe_path

router = APIRouter(prefix="/api/tasks", tags=["tasks"])

STATUS_LABEL = {
    "pending_parse": "待解析", "parsing": "解析中", "awaiting_confirm": "待确认",
    "queued": "排队中", "downloading": "下载中", "paused": "已暂停",
    "completed": "已完成", "failed": "失败", "cancelled": "已取消",
}


def _can_manage(user: User, task: Task) -> bool:
    return user.role.code == "super_admin" or task.created_by == user.id


def _task_dict(t: Task) -> dict:
    return {
        "id": t.id,
        "task_no": t.task_no,
        "source_type": t.source_type,
        "source_url": t.source_url,
        "title": t.title,
        "file_name": t.file_name,
        "total_size": t.total_size,
        "downloaded_size": t.downloaded_size,
        "progress": t.progress,
        "speed": t.speed,
        "status": t.status,
        "status_label": STATUS_LABEL.get(t.status, t.status),
        "error": t.error,
        "created_by": t.creator.username if t.creator else "-",
        "created_by_id": t.created_by,
        "created_at": t.created_at.isoformat(),
        "finished_at": t.finished_at.isoformat() if t.finished_at else None,
        "options": t.options or {},
    }


@router.get("")
def list_tasks(
    status: str = "",
    source_type: str = "",
    q: str = "",
    page: int = 1,
    page_size: int = 10,
    user: User = Depends(get_current_user),
    db: SASession = Depends(get_db),
):
    page, page_size = max(1, page), min(50, max(1, page_size))
    cond = []
    if user.role.code != "super_admin":
        cond.append(Task.created_by == user.id)
    if status:
        cond.append(Task.status == status)
    if source_type:
        cond.append(Task.source_type == source_type)
    if q:
        cond.append(or_(Task.title.contains(q), Task.source_url.contains(q), Task.task_no.contains(q)))
    base = select(Task).where(*cond) if cond else select(Task)
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.scalars(base.order_by(Task.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return ok({"total": total, "items": [_task_dict(t) for t in rows]})


@router.get("/{task_id}")
def task_detail(task_id: str, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(404, "任务不存在")
    if not _can_manage(user, t):
        raise HTTPException(403, "无权查看该任务")
    d = _task_dict(t)
    # 预计剩余时间（仅下载中且速度有效时给出）
    eta = None
    if t.status == "downloading" and (t.speed or 0) > 0:
        eta = _eta_seconds(t.total_size or 0, t.downloaded_size or 0, t.speed or 0)
    d["eta_seconds"] = eta
    # 队列位置：全局 FIFO（与调度器一致），仅 queued 状态有值
    pos, qtotal = None, None
    if t.status == "queued":
        queued = db.scalars(select(Task).where(Task.status == "queued").order_by(Task.created_at.asc(), Task.id.asc())).all()
        qtotal = len(queued)
        for i, qt in enumerate(queued, start=1):
            if qt.id == t.id:
                pos = i
                break
    d["queue_position"] = pos
    d["queue_total"] = qtotal
    # 每文件进度（B站单文件 / 夸克多文件 / BT 多文件）
    d["file_progress"] = _task_files_for(t.id)
    files = db.scalars(select(FileItem).where(FileItem.task_id == t.id)).all()
    root_p = None
    try:
        from .files import _root

        root_p = _root()
    except Exception:
        root_p = None
    d["files"] = [
        {
            "id": f.id,
            "name": f.name,
            "size": f.size,
            "rel_path": f.rel_path,
            "exists": bool(root_p is not None and (root_p / f.rel_path).exists()),
        }
        for f in files
    ]
    return ok(d)


@router.post("/{task_id}/action")
def task_action(task_id: str, body: dict, request: Request, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    action = (body or {}).get("action", "")
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(404, "任务不存在")
    if not _can_manage(user, t):
        raise HTTPException(403, "无权操作该任务")
    try:
        if action == "pause":
            pause_task(task_id)
            msg = "已暂停"
        elif action == "resume":
            resume_task(task_id)
            msg = "已重新排队"
        elif action == "cancel":
            removed = cancel_task(task_id)
            msg = f"已取消，清理 {len(removed)} 个临时文件"
        elif action == "retry":
            retry_task(task_id)
            msg = "已重新排队重试"
        else:
            raise HTTPException(400, f"未知操作 {action}")
    except Exception as e:
        write_op_log(module="task", action=action, obj=t.task_no, result="failure", user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail=str(e))
        raise HTTPException(400, str(e))
    write_op_log(module="task", action=action, obj=t.task_no, user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail=msg)
    return ok(msg=msg)


@router.delete("/{task_id}")
def delete_task(task_id: str, request: Request, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(404, "任务不存在")
    if not _can_manage(user, t):
        raise HTTPException(403, "无权删除该任务")
    if t.status in ("downloading", "queued", "parsing"):
        raise HTTPException(400, "任务进行中，请先取消再删除")
    # 不删除文件库记录对应文件本体（保留历史）；仅删任务记录与其每文件进度
    for f in db.scalars(select(FileItem).where(FileItem.task_id == t.id)).all():
        f.task_id = None
    db.execute(sa_delete(TaskFile).where(TaskFile.task_id == t.id))
    db.delete(t)
    db.commit()
    write_op_log(module="task", action="delete", obj=t.task_no, user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail="删除任务记录（文件保留）")
    return ok(msg="任务记录已删除")


# ---------- 保留天数：过期任务清理（手动触发） ----------
@router.post("/purge-expired")
def purge_expired(request: Request, body: dict | None = None, admin: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    """按 retention_days 清理过期终态任务（仅管理员；仅删任务历史，保留文件库产物）。"""
    if admin.role.code != "super_admin":
        raise HTTPException(403, "仅超级管理员可执行清理")
    from ..scheduler import purge_expired_tasks

    days = None
    if body and body.get("days") is not None:
        try:
            days = int(body["days"])
        except Exception:
            raise HTTPException(400, "days 必须为整数")
        if days < 1 or days > 3650:
            raise HTTPException(400, "days 需在 1-3650 之间")
    res = purge_expired_tasks(days)
    detail = (
        f"按保留天数 {res['days']} 天清理过期任务：清理过期任务 {res['removed_tasks']} 条、"
        f"文件库记录 {res['removed_files']} 条（磁盘文件 {res['removed_disk_files']} 个）、"
        f"夸克遗留临时目录 {res['cleaned_temp_dirs']} 个、遗留 .part {res['removed_part_files']} 个、"
        f".torrent 缓存 {res['removed_metadata_torrents']} 个、陈旧解析记录 {res['removed_parse_records']} 条"
    )
    write_op_log(module="task", action="purge_expired", obj="tasks", user=admin, ip=get_client_ip(request), ua=get_client_ua(request), detail=detail)
    return ok(res, msg=detail)


# ---------- SSE 进度推送 ----------
_client_queues: list[queue.Queue] = []


def broadcast_tasks_update() -> None:
    """调度器/操作后调用：向所有 SSE 客户端广播刷新信号。"""
    for q in list(_client_queues):
        try:
            q.put_nowait("refresh")
        except Exception:
            pass


@router.get("/sse/events")
async def sse_events(user: User = Depends(get_current_user)):
    q: queue.Queue = queue.Queue()
    _client_queues.append(q)

    async def gen():
        import datetime as dt

        try:
            yield f"event: connected\ndata: {json.dumps({'ok': True})}\n\n"
            while True:
                try:
                    q.get_nowait()
                    # 有更新信号：推送当前用户任务摘要
                    with __import__("app.config", fromlist=["SessionLocal"]).SessionLocal() as db:
                        cond = [] if user.role.code == "super_admin" else [Task.created_by == user.id]
                        rows = db.scalars(select(Task).where(*cond).order_by(Task.updated_at.desc()).limit(50) if cond else select(Task).order_by(Task.updated_at.desc()).limit(50)).all()
                        payload = [_task_dict(t) for t in rows]
                    yield f"event: tasks\ndata: {json.dumps({'ts': dt.datetime.now().isoformat(), 'tasks': payload}, ensure_ascii=False)}\n\n"
                except queue.Empty:
                    # 周期性心跳 + 数据推送
                    with __import__("app.config", fromlist=["SessionLocal"]).SessionLocal() as db:
                        cond = [] if user.role.code == "super_admin" else [Task.created_by == user.id]
                        rows = db.scalars(select(Task).where(*cond).order_by(Task.updated_at.desc()).limit(50) if cond else select(Task).order_by(Task.updated_at.desc()).limit(50)).all()
                        payload = [_task_dict(t) for t in rows]
                    yield f"event: tasks\ndata: {json.dumps({'ts': dt.datetime.now().isoformat(), 'tasks': payload}, ensure_ascii=False)}\n\n"
                await asyncio.sleep(2)
        finally:
            try:
                _client_queues.remove(q)
            except ValueError:
                pass

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
