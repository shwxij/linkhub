# 统一响应格式 + 日志服务
from __future__ import annotations

import datetime as dt
import json
from typing import Any

from .config import SessionLocal
from .models import LoginLog, OpLog
from .security import mask_secret


def ok(data: Any = None, msg: str = "success") -> dict:
    return {"code": 0, "msg": msg, "data": data}


def err(msg: str, code: int = 1, status: int | None = None) -> dict:
    return {"code": code, "msg": msg, "data": None}


def write_op_log(
    *,
    module: str,
    action: str,
    obj: str | None = None,
    result: str = "success",
    detail: str | None = None,
    user=None,
    ip: str | None = None,
    ua: str | None = None,
) -> None:
    """独立数据库会话写操作日志，避免事务耦合。"""
    with SessionLocal() as db:
        db.add(
            OpLog(
                time=dt.datetime.now(dt.timezone.utc),
                user_id=user.id if user else None,
                username=user.username if user else "system",
                ip=ip,
                user_agent=ua,
                module=module,
                action=action,
                object=obj,
                result=result,
                detail=_sanitize_detail(detail),
            )
        )
        db.commit()


def write_login_log(*, username: str, success: bool, ip: str | None, ua: str | None, message: str) -> None:
    with SessionLocal() as db:
        db.add(
            LoginLog(
                time=dt.datetime.now(dt.timezone.utc),
                username=username,
                success=success,
                ip=ip,
                user_agent=ua,
                message=message,
            )
        )
        db.commit()


SENSITIVE_KEYS = {"cookie", "password", "password_hash", "token", "secret"}


def _sanitize_detail(detail: str | None) -> str | None:
    if not detail:
        return detail
    try:
        obj = json.loads(detail) if detail.strip().startswith("{") else None
    except Exception:
        obj = None
    if obj and isinstance(obj, dict):
        for k in list(obj.keys()):
            if any(s in k.lower() for s in SENSITIVE_KEYS):
                obj[k] = mask_secret(str(obj[k]))
        return json.dumps(obj, ensure_ascii=False)
    # 纯文本：对疑似 cookie 字符串脱敏
    for kw in ("cookie", "Cookie", "SESSDATA", "passwd", "password"):
        if kw in detail:
            # 简单策略：出现敏感词的整段打码
            return mask_secret(detail)
    return detail
