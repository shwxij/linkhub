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
    douyin_enc = cookies.get(f"douyin:{user.id}")
    wechat_enc = cookies.get(f"wechat:{user.id}")
    cfg_view = dict(cfg)
    # 密文无法用当前环境密钥解密（如数据库跨环境迁移）时按「未配置」展示，不抛 500
    bili_ok = bool(bili_enc) and _decrypt_ok(bili_enc)
    quark_ok = bool(quark_enc) and _decrypt_ok(quark_enc)
    douyin_ok = bool(douyin_enc) and _decrypt_ok(douyin_enc)
    wechat_ok = bool(wechat_enc) and _decrypt_ok(wechat_enc)
    cfg_view["bili_cookie_masked"] = mask_secret(decrypt_secret(bili_enc)) if bili_ok else ""
    cfg_view["quark_cookie_masked"] = mask_secret(decrypt_secret(quark_enc)) if quark_ok else ""
    cfg_view["douyin_cookie_masked"] = mask_secret(decrypt_secret(douyin_enc)) if douyin_ok else ""
    cfg_view["wechat_cookie_masked"] = mask_secret(decrypt_secret(wechat_enc)) if wechat_ok else ""
    cfg_view["has_bili_cookie"] = bili_ok
    cfg_view["has_quark_cookie"] = quark_ok
    cfg_view["has_douyin_cookie"] = douyin_ok
    cfg_view["has_wechat_cookie"] = wechat_ok
    # 平台共享 Cookie 状态（脱敏；仅超管可改）
    from ..cookie_store import is_shared_enabled, platform_cookie_status

    cfg_view["share_platform_cookies"] = is_shared_enabled()
    # 各平台当前是否「共享给全部用户」（总开关关闭时全部为 False）
    cfg_view["share_cookie_kinds"] = {k: is_shared_enabled(kind=k) for k in ("bili", "quark", "douyin", "wechat")}
    cfg_view["bili_cookie_shared_masked"] = platform_cookie_status("bili")["masked"]
    cfg_view["quark_cookie_shared_masked"] = platform_cookie_status("quark")["masked"]
    cfg_view["douyin_cookie_shared_masked"] = platform_cookie_status("douyin")["masked"]
    cfg_view["wechat_cookie_shared_masked"] = platform_cookie_status("wechat")["masked"]
    cfg_view["has_bili_cookie_shared"] = platform_cookie_status("bili")["has"]
    cfg_view["has_quark_cookie_shared"] = platform_cookie_status("quark")["has"]
    cfg_view["has_douyin_cookie_shared"] = platform_cookie_status("douyin")["has"]
    cfg_view["has_wechat_cookie_shared"] = platform_cookie_status("wechat")["has"]
    # 当前用户实际生效的 Cookie 来源：user（本人）/ shared（平台共享，需超管开启）/ none
    from ..cookie_store import resolve_cookie

    _b, _bs = resolve_cookie("bili", user)
    _q, _qs = resolve_cookie("quark", user)
    _d, _ds = resolve_cookie("douyin", user)
    _w, _ws = resolve_cookie("wechat", user)
    cfg_view["effective_bili_cookie_source"] = _bs
    cfg_view["effective_quark_cookie_source"] = _qs
    cfg_view["effective_douyin_cookie_source"] = _ds
    cfg_view["effective_wechat_cookie_source"] = _ws
    try:
        cfg_view["disk_free"] = shutil.disk_usage(cfg.get("download_root") or str(DOWNLOAD_DIR)).free
    except Exception:
        cfg_view["disk_free"] = 0
    return ok(cfg_view)


@router.put("/settings")
def update_settings(req: SettingsUpdateReq, request: Request, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    """保存设置：
    - 个人 Cookie（bili_cookie / quark_cookie / douyin_cookie / wechat_cookie）：任意登录用户均可保存/更新自己的 Cookie（按 user.id 隔离加密存储）；
    - 平台共享 Cookie 与共享开关（*_cookie_shared / share_platform_cookies / share_cookie_kinds / clear_cookie_shared）：仅超级管理员可修改；
      普通用户未配置个人 Cookie 时默认回退到管理员共享的 Cookie（个人 Cookie 永远优先）；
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
    if "douyin_cookie" in data and data["douyin_cookie"]:
        cookies[f"douyin:{user.id}"] = encrypt_secret(data["douyin_cookie"])
        changes.append("抖音 Cookie 已加密保存（脱敏）")
    if "wechat_cookie" in data and data["wechat_cookie"]:
        cookies[f"wechat:{user.id}"] = encrypt_secret(data["wechat_cookie"])
        changes.append("视频号 Cookie 已加密保存（脱敏）")
    if "bili_cookie" in data or "quark_cookie" in data or "douyin_cookie" in data or "wechat_cookie" in data:
        _save_cookies(cookies)
    # 平台共享 Cookie 与共享开关（仅超管）
    shared_keys = (
        "bili_cookie_shared",
        "quark_cookie_shared",
        "douyin_cookie_shared",
        "wechat_cookie_shared",
        "share_platform_cookies",
        "share_cookie_kinds",
        "clear_cookie_shared",
        "mirror_admin_cookie_to_shared",
    )
    wants_shared = [k for k in shared_keys if k in data]
    if wants_shared and user.role.code != "super_admin":
        raise HTTPException(403, "仅超级管理员可配置平台共享 Cookie")
    if wants_shared:
        from ..cookie_store import COOKIE_KINDS, clear_platform_cookie, is_shared_enabled, set_platform_cookie, set_shared_enabled

        # 先写共享 Cookie 密文（空字符串不写入），再处理开关
        _kind_name = {"bili": "B站", "quark": "夸克", "douyin": "抖音", "wechat": "视频号"}
        for kind in ("bili", "quark", "douyin", "wechat"):
            val = data.get(f"{kind}_cookie_shared")
            if val:
                set_platform_cookie(kind, val)
                changes.append(f"{_kind_name[kind]} 平台共享 Cookie 已加密保存（脱敏）")
        if "share_platform_cookies" in data:
            set_shared_enabled(bool(data["share_platform_cookies"]))
            changes.append(f"平台共享 Cookie 总开关 -> {'开启' if data['share_platform_cookies'] else '关闭'}")
        if isinstance(data.get("share_cookie_kinds"), dict):
            for k, v in data["share_cookie_kinds"].items():
                if k in COOKIE_KINDS and v is not None:
                    set_shared_enabled(bool(v), kind=k)
                    changes.append(f"平台共享 Cookie {_kind_name[k]} 开关 -> {'共享' if v else '不共享'}")
            # 未显式给总开关时：单独打开任一平台共享 → 自动开启总开关（避免「勾了平台却不生效」）
            if "share_platform_cookies" not in data and any(k in COOKIE_KINDS and bool(v) for k, v in data["share_cookie_kinds"].items()) and not is_shared_enabled():
                set_shared_enabled(True)
                changes.append("平台共享 Cookie 总开关 -> 开启（随单平台共享自动开启）")
        if data.get("clear_cookie_shared"):
            for k in data["clear_cookie_shared"]:
                if k in COOKIE_KINDS and clear_platform_cookie(k):
                    changes.append(f"已清除 {_kind_name[k]} 平台共享 Cookie")
        # 把超管本人的个人 Cookie 镜像为平台共享 Cookie（服务端解密后重新加密写入，明文不出服务端）
        if data.get("mirror_admin_cookie_to_shared"):
            m = data["mirror_admin_cookie_to_shared"]
            if m is True:
                targets = list(COOKIE_KINDS)
            elif isinstance(m, list):
                targets = [k for k in m if k in COOKIE_KINDS]
            else:
                targets = []
            cookies_now = _load_cookies()
            # 复制后是否自动勾选「共享给全部用户」：显式关总开关时尊重用户；否则有复制成功即开启
            auto_on = bool(data.get("share_platform_cookies", True))
            copied, missing = [], []
            for k in targets:
                enc = cookies_now.get(f"{k}:{user.id}")
                plain = None
                if enc and _decrypt_ok(enc):
                    plain = decrypt_secret(enc)
                if not plain:
                    missing.append(_kind_name[k])
                    continue
                cookies_now[f"{k}:shared"] = encrypt_secret(plain)
                copied.append(k)
            if copied:
                _save_cookies(cookies_now)
                changes.append(f"已把管理员的个人 Cookie 复制为平台共享：{'、'.join(_kind_name[k] for k in copied)}")
                if auto_on:
                    # 显式要求不共享的平台：先复位总开关（清空 kinds），再写回，保证「复制即共享」但尊重显式关闭
                    explicit = data.get("share_cookie_kinds") if isinstance(data.get("share_cookie_kinds"), dict) else {}
                    set_shared_enabled(True)
                    changes.append("平台共享 Cookie 总开关 -> 开启（随复制自动开启）")
                    for k in COOKIE_KINDS:
                        if explicit.get(k) is False:
                            set_shared_enabled(False, kind=k)
                            changes.append(f"平台共享 Cookie {_kind_name[k]} 开关 -> 不共享（显式保留）")
                        elif k not in copied:
                            # 未复制成功（管理员未配置该平台个人 Cookie）→ 明确不共享，避免「未配置却显示共享中」
                            set_shared_enabled(False, kind=k)
                        else:
                            set_shared_enabled(True, kind=k)
            if missing:
                changes.append(f"以下平台未配置管理员个人 Cookie，未复制：{'、'.join(missing)}")
            if not copied and not missing:
                changes.append("没有可复制的平台（未指定有效平台名）")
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
    if kind not in ("bili", "quark", "douyin", "wechat"):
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
