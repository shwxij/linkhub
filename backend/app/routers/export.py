# 导出路由：任务/解析/操作日志/登录日志 -> Excel(.xlsx) / CSV
from __future__ import annotations

import csv
import io
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as SASession

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from ..deps import get_client_ip, get_client_ua, get_current_user, get_db, require_admin
from ..models import LoginLog, OpLog, ParseRecord, Task, User
from ..services import write_op_log

router = APIRouter(prefix="/api/export", tags=["export"])


def _filter_tasks(db: SASession, params: dict, user: User):
    cond = []
    if user.role.code != "super_admin":
        cond.append(Task.created_by == user.id)
    if params.get("status"):
        cond.append(Task.status == params["status"])
    if params.get("source_type"):
        cond.append(Task.source_type == params["source_type"])
    if params.get("q"):
        cond.append(or_(Task.title.contains(params["q"]), Task.source_url.contains(params["q"])))
    base = select(Task).where(*cond) if cond else select(Task)
    return db.scalars(base.order_by(Task.created_at.desc())).all()


def _filter_parses(db: SASession, params: dict, user: User):
    import datetime as dt

    cond = [] if user.role.code == "super_admin" else [ParseRecord.created_by == user.id]
    if params.get("source_type"):
        cond.append(ParseRecord.source_type == params["source_type"])
    if params.get("q"):
        cond.append(ParseRecord.raw_input.contains(params["q"]) | ParseRecord.id.contains(params["q"]))
    if params.get("start"):
        cond.append(ParseRecord.created_at >= dt.datetime.fromisoformat(params["start"]))
    if params.get("end"):
        cond.append(ParseRecord.created_at <= dt.datetime.fromisoformat(params["end"]))
    base = select(ParseRecord).where(*cond) if cond else select(ParseRecord)
    return db.scalars(base.order_by(ParseRecord.created_at.desc())).all()


def _filter_ops(db: SASession, params: dict, user: User):
    import datetime as dt

    cond = [] if user.role.code == "super_admin" else [OpLog.user_id == user.id]
    for k, col in (("module", OpLog.module), ("action", OpLog.action), ("result", OpLog.result)):
        if params.get(k):
            cond.append(col == params[k])
    if params.get("q"):
        cond.append(or_(OpLog.username.contains(params["q"]), OpLog.object.contains(params["q"])))
    if params.get("start"):
        cond.append(OpLog.time >= dt.datetime.fromisoformat(params["start"]))
    if params.get("end"):
        cond.append(OpLog.time <= dt.datetime.fromisoformat(params["end"]))
    base = select(OpLog).where(*cond) if cond else select(OpLog)
    return db.scalars(base.order_by(OpLog.time.desc())).all()


def _filter_login_logs(db: SASession, params: dict, user: User):
    import datetime as dt

    cond = [] if user.role.code == "super_admin" else [LoginLog.username == user.username]
    if params.get("username"):
        cond.append(LoginLog.username.contains(params["username"]))
    if params.get("success") in ("true", "false"):
        cond.append(LoginLog.success == (params["success"] == "true"))
    if params.get("start"):
        cond.append(LoginLog.time >= dt.datetime.fromisoformat(params["start"]))
    if params.get("end"):
        cond.append(LoginLog.time <= dt.datetime.fromisoformat(params["end"]))
    base = select(LoginLog).where(*cond) if cond else select(LoginLog)
    return db.scalars(base.order_by(LoginLog.time.desc())).all()


TASK_HEADERS = ["任务号", "类型", "标题", "文件名", "大小(字节)", "已下载(字节)", "进度%", "速度(B/s)", "状态", "创建人", "创建时间", "完成时间", "错误信息", "原始链接"]
STATUS_LABEL = {"pending_parse": "待解析", "parsing": "解析中", "awaiting_confirm": "待确认", "queued": "排队中", "downloading": "下载中", "paused": "已暂停", "completed": "已完成", "failed": "失败", "cancelled": "已取消"}
TYPE_LABEL = {"bilibili": "B站", "quark": "夸克", "bt": "BT", "douyin": "抖音", "sph": "视频号"}


def _task_rows(items):
    for t in items:
        yield [
            t.task_no, TYPE_LABEL.get(t.source_type, t.source_type), t.title or "", t.file_name or "",
            t.total_size, t.downloaded_size, round(t.progress, 1), t.speed,
            STATUS_LABEL.get(t.status, t.status), t.creator.username if t.creator else "-",
            t.created_at.strftime("%Y-%m-%d %H:%M:%S"), t.finished_at.strftime("%Y-%m-%d %H:%M:%S") if t.finished_at else "",
            t.error or "", t.source_url,
        ]


PARSE_HEADERS = ["ID", "类型", "发现链接数", "有效", "未知", "创建人", "时间", "原始输入"]
def _parse_rows(items):
    for p in items:
        yield [p.id, p.source_type, p.links_found, p.links_valid, p.links_unknown, p.creator.username if p.creator else "-", p.created_at.strftime("%Y-%m-%d %H:%M:%S"), (p.raw_input or "")[:200]]


OPS_HEADERS = ["时间", "操作人", "IP", "模块", "动作", "对象", "结果", "变更摘要"]
def _ops_rows(items):
    for r in items:
        yield [r.time.strftime("%Y-%m-%d %H:%M:%S"), r.username, r.ip or "", r.module, r.action, r.object or "", r.result, r.detail or ""]


LOGIN_HEADERS = ["时间", "用户名", "结果", "IP", "消息"]
def _login_rows(items):
    for r in items:
        yield [r.time.strftime("%Y-%m-%d %H:%M:%S"), r.username, "成功" if r.success else "失败", r.ip or "", r.message or ""]


def _make_xlsx(title: str, headers: list, rows) -> io.BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = title[:30]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", start_color="4472C4")
    for row in rows:
        ws.append(list(row))
    # 简单列宽
    for i, h in enumerate(headers, 1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = min(40, max(10, len(str(h)) + 8))
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _make_csv(headers: list, rows) -> io.BytesIO:
    buf = io.StringIO()
    # BOM 便于 Excel 打开中文
    buf.write("\ufeff")
    w = csv.writer(buf)
    w.writerow(headers)
    for row in rows:
        w.writerow(list(row))
    data = buf.getvalue().encode("utf-8")
    return io.BytesIO(data)


def _export_response(kind: str, fmt: str, headers: list, rows, params: dict, count: int, user: User, request: Request):
    if fmt == "csv":
        buf = _make_csv(headers, rows)
        media = "text/csv; charset=utf-8"
    else:
        buf = _make_xlsx(kind, headers, rows)
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    fname = f"linkhub_{kind}_{__import__('datetime').datetime.now().strftime('%Y%m%d_%H%M%S')}.{fmt}"
    # 导出写操作日志（含筛选条件与条数）
    filter_desc = json.dumps({k: v for k, v in params.items() if v}, ensure_ascii=False)
    write_op_log(module="export", action=f"export_{kind}", obj=fname, user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail=f"导出 {count} 条，筛选：{filter_desc or '全部'}")
    return StreamingResponse(
        buf,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{__import__('urllib.parse', fromlist=['quote']).quote(fname)}"},
    )


@router.get("/tasks")
def export_tasks(fmt: str = "xlsx", status: str = "", source_type: str = "", q: str = "", request: Request = None, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    params = {"status": status, "source_type": source_type, "q": q}
    items = _filter_tasks(db, params, user)
    return _export_response("tasks", fmt, TASK_HEADERS, _task_rows(items), params, len(items), user, request)


@router.get("/parses")
def export_parses(fmt: str = "xlsx", source_type: str = "", q: str = "", start: str = "", end: str = "", request: Request = None, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    params = {"source_type": source_type, "q": q, "start": start, "end": end}
    items = _filter_parses(db, params, user)
    return _export_response("parses", fmt, PARSE_HEADERS, _parse_rows(items), params, len(items), user, request)


@router.get("/ops")
def export_ops(fmt: str = "xlsx", module: str = "", action: str = "", result: str = "", q: str = "", start: str = "", end: str = "", request: Request = None, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    params = {"module": module, "action": action, "result": result, "q": q, "start": start, "end": end}
    items = _filter_ops(db, params, user)
    return _export_response("ops", fmt, OPS_HEADERS, _ops_rows(items), params, len(items), user, request)


@router.get("/login_logs")
def export_login_logs(fmt: str = "xlsx", username: str = "", success: str = "", start: str = "", end: str = "", request: Request = None, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    params = {"username": username, "success": success, "start": start, "end": end}
    items = _filter_login_logs(db, params, user)
    return _export_response("login_logs", fmt, LOGIN_HEADERS, _login_rows(items), params, len(items), user, request)
