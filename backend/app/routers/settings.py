# 设置 + 通知路由
from __future__ import annotations

import json
import shutil

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session as SASession

from ..config import DOWNLOAD_DIR, SessionLocal
from ..deps import get_client_ip, get_client_ua, get_current_user, get_db, require_admin
from ..models import Notification, Setting, User
from ..schemas import MarkReadReq, SettingsUpdateReq
from ..scheduler import get_settings, save_settings
from ..security import _decrypt_ok, decrypt_secret, encrypt_secret, mask_secret
from ..services import ok, write_op_log

router = APIRouter(prefix="/api", tags=["settings"])


# ---------- 设置 ----------
@router.get("/settings")
def read_settings(user: User = Depends(get_current_user)):
    cfg = get_settings()
    # Cookie 脱敏展示
    cookies = _load_cookies()
    bili_enc = cookies.get(f"bili:{user.id}")
    quark_enc = cookies.get(f"quark:{user.id}")
    cfg_view = dict(cfg)
    # 密文无法用当前环境密钥解密（如数据库跨环境迁移）时按「未配置」展示，不抛 500
    bili_ok = bool(bili_enc) and _decrypt_ok(bili_enc)
    quark_ok = bool(quark_enc) and _decrypt_ok(quark_enc)
    cfg_view["bili_cookie_masked"] = mask_secret(decrypt_secret(bili_enc)) if bili_ok else ""
    cfg_view["quark_cookie_masked"] = mask_secret(decrypt_secret(quark_enc)) if quark_ok else ""
    cfg_view["has_bili_cookie"] = bili_ok
    cfg_view["has_quark_cookie"] = quark_ok
    # 平台共享 Cookie 状态（脱敏；仅超管可改）
    from ..cookie_store import is_shared_enabled, platform_cookie_status

    cfg_view["share_platform_cookies"] = is_shared_enabled()
    cfg_view["bili_cookie_shared_masked"] = platform_cookie_status("bili")["masked"]
    cfg_view["quark_cookie_shared_masked"] = platform_cookie_status("quark")["masked"]
    cfg_view["has_bili_cookie_shared"] = platform_cookie_status("bili")["has"]
    cfg_view["has_quark_cookie_shared"] = platform_cookie_status("quark")["has"]
    # 当前用户实际生效的 Cookie 来源：user（本人）/ shared（平台共享，需超管开启）/ none
    from ..cookie_store import resolve_cookie

    _b, _bs = resolve_cookie("bili", user)
    _q, _qs = resolve_cookie("quark", user)
    cfg_view["effective_bili_cookie_source"] = _bs
    cfg_view["effective_quark_cookie_source"] = _qs
    try:
        cfg_view["disk_free"] = shutil.disk_usage(cfg.get("download_root") or str(DOWNLOAD_DIR)).free
    except Exception:
        cfg_view["disk_free"] = 0
    return ok(cfg_view)


@router.put("/settings")
def update_settings(req: SettingsUpdateReq, request: Request, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    """保存设置：
    - Cookie（bili_cookie / quark_cookie）：任意登录用户均可保存/更新自己的 Cookie（按 user.id 隔离加密存储）；
    - 全局字段（download_root / max_concurrent / speed_limit_per_task / retention_days）：仅超级管理员可修改。
    """
    data = req.model_dump(exclude_none=True)
    changes: list[str] = []
    global_keys = ("download_root", "max_concurrent", "speed_limit_per_task", "retention_days")
    wants_global = [k for k in global_keys if k in data]
    if wants_global and user.role.code != "super_admin":
        raise HTTPException(403, "仅超级管理员可修改全局设置；普通用户可保存个人 Cookie")
    if wants_global:
        cfg = get_settings()
        for k in global_keys:
            if k in data and data[k] != cfg.get(k):
                changes.append(f"{k}: {cfg.get(k)} -> {data[k]}")
                cfg[k] = data[k]
        # 校验下载根目录
        if "download_root" in data:
            from pathlib import Path

            p = Path(data["download_root"])
            if not p.exists():
                raise HTTPException(400, f"目录不存在: {data['download_root']}")
            if not p.is_dir():
                raise HTTPException(400, f"不是目录: {data['download_root']}")
        save_settings({k: v for k, v in cfg.items() if not k.endswith("masked")})
    # Cookie（用户级，按当前登录用户 id 存储，互不可见）
    cookies = _load_cookies()
    if "bili_cookie" in data and data["bili_cookie"]:
        cookies[f"bili:{user.id}"] = encrypt_secret(data["bili_cookie"])
        changes.append("B站 Cookie 已加密保存（脱敏）")
    if "quark_cookie" in data and data["quark_cookie"]:
        cookies[f"quark:{user.id}"] = encrypt_secret(data["quark_cookie"])
        changes.append("夸克 Cookie 已加密保存（脱敏）")
    if "bili_cookie" in data or "quark_cookie" in data:
        _save_cookies(cookies)
    # 平台共享 Cookie 与共享开关（仅超管）
    shared_keys = ("bili_cookie_shared", "quark_cookie_shared", "share_platform_cookies")
    wants_shared = [k for k in shared_keys if k in data]
    if wants_shared and user.role.code != "super_admin":
        raise HTTPException(403, "仅超级管理员可配置平台共享 Cookie")
    if wants_shared:
        from ..cookie_store import set_platform_cookie, set_shared_enabled

        if data.get("bili_cookie_shared"):
            set_platform_cookie("bili", data["bili_cookie_shared"])
            changes.append("B站 平台共享 Cookie 已加密保存（脱敏）")
        if data.get("quark_cookie_shared"):
            set_platform_cookie("quark", data["quark_cookie_shared"])
            changes.append("夸克 平台共享 Cookie 已加密保存（脱敏）")
        if "share_platform_cookies" in data:
            set_shared_enabled(bool(data["share_platform_cookies"]))
            changes.append(f"平台共享 Cookie 开关 -> {'开启' if data['share_platform_cookies'] else '关闭'}")
    write_op_log(module="settings", action="update", obj=f"user:{user.username}", user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail="; ".join(changes) or "无变更")
    return ok(msg="设置已更新")


def _load_cookies() -> dict:
    with SessionLocal() as s:
        obj = s.get(Setting, "cookies")
        return json.loads(obj.value) if obj else {}


def _save_cookies(cookies: dict) -> None:
    with SessionLocal() as s:
        obj = s.get(Setting, "cookies")
        if obj:
            obj.value = json.dumps(cookies, ensure_ascii=False)
        else:
            s.add(Setting(key="cookies", value=json.dumps(cookies, ensure_ascii=False)))
        s.commit()


@router.delete("/settings/cookie/{kind}")
def clear_cookie(kind: str, request: Request, user: User = Depends(get_current_user)):
    if kind not in ("bili", "quark"):
        raise HTTPException(400, "类型错误")
    cookies = _load_cookies()
    key = f"{kind}:{user.id}"
    if key in cookies:
        del cookies[key]
        _save_cookies(cookies)
        write_op_log(module="settings", action="clear_cookie", obj=f"user:{user.username}", user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail=f"清除自己的 {kind} Cookie")
    return ok(msg="Cookie 已清除")


# ---------- 通知 ----------
@router.get("/notifications")
def list_notifications(
    unread_only: bool = False,
    page: int = 1,
    page_size: int = 10,
    user: User = Depends(get_current_user),
    db: SASession = Depends(get_db),
):
    from sqlalchemy import func

    page, page_size = max(1, page), min(50, max(1, page_size))
    cond = [Notification.user_id == user.id]
    if unread_only:
        cond.append(Notification.is_read == False)  # noqa: E712
    unread_total = db.scalar(
        select(func.count(Notification.id)).where(Notification.user_id == user.id, Notification.is_read == False)  # noqa: E712
    )
    total = db.scalar(select(func.count(Notification.id)).where(*cond))
    rows = db.scalars(
        select(Notification).where(*cond).order_by(Notification.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return ok(
        {
            "total": total,
            "unread": unread_total or 0,
            "items": [
                {
                    "id": n.id,
                    "title": n.title,
                    "content": n.content,
                    "level": n.level,
                    "is_read": n.is_read,
                    "created_at": n.created_at.isoformat(),
                }
                for n in rows
            ],
        }
    )


@router.post("/notifications/read")
def mark_read(req: MarkReadReq, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    if req.ids:
        for nid in req.ids:
            n = db.get(Notification, nid)
            if n and n.user_id == user.id:
                n.is_read = True
    else:
        for n in db.scalars(select(Notification).where(Notification.user_id == user.id, Notification.is_read == False)).all():  # noqa: E712
            n.is_read = True
    db.commit()
    return ok(msg="已标记已读")
