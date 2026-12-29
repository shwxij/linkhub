# 文件库：列表（类型/大小筛选/存储统计）、预览、下载（权限校验）、删除/批量删除
from __future__ import annotations

import mimetypes
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as SASession

from ..config import DOWNLOAD_DIR
from ..deps import get_client_ip, get_client_ua, get_current_user, get_db
from ..models import FileItem, Task, User
from ..scheduler import get_settings
from ..services import ok, write_op_log
from ..security import resolve_safe_path, sanitize_filename

router = APIRouter(prefix="/api/files", tags=["files"])

# 扩展名 -> 文件类型分组（用于前端筛选、预览与存储占用统计）
KIND_EXTS: dict[str, tuple[str, ...]] = {
    "image": ("jpg", "jpeg", "png", "gif", "webp", "bmp", "svg", "ico", "avif", "heic"),
    "video": ("mp4", "mkv", "avi", "mov", "wmv", "flv", "webm", "m4v", "ts", "3gp", "rmvb"),
    "audio": ("mp3", "flac", "wav", "aac", "ogg", "m4a", "wma", "opus", "ape"),
    "archive": ("zip", "rar", "7z", "tar", "gz", "bz2", "xz", "iso", "tgz"),
    "doc": ("pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "md", "csv", "epub", "log"),
}
KIND_LABEL = {"image": "图片", "video": "视频", "audio": "音频", "archive": "压缩包", "doc": "文档", "other": "其他"}
PREVIEWABLE_KINDS = {"image", "video", "audio"}


def _ext(name: str) -> str:
    n = (name or "").lower()
    return n.rsplit(".", 1)[-1] if "." in n else ""


def kind_of(name: str) -> str:
    ext = _ext(name)
    for k, exts in KIND_EXTS.items():
        if ext in exts:
            return k
    return "other"


def _root() -> Path:
    return Path(get_settings().get("download_root") or DOWNLOAD_DIR)


def _scope(user: User) -> list:
    """当前用户可见的数据范围：管理员全部，普通用户仅本人。"""
    return [] if user.role.code == "super_admin" else [FileItem.created_by == user.id]


def _kind_cond(kind: str):
    """按文件类型生成 SQL 条件（扩展名匹配；other 为不含任何已知扩展名）。"""
    if kind == "other":
        known = [e for exts in KIND_EXTS.values() for e in exts]
        return ~or_(*[func.lower(FileItem.name).like(f"%.{e}") for e in known])
    exts = KIND_EXTS.get(kind, ())
    return or_(*[func.lower(FileItem.name).like(f"%.{e}") for e in exts])


def _file_dict(f: FileItem) -> dict:
    k = kind_of(f.name)
    root = _root()
    abs_path = str((root / f.rel_path).resolve())
    return {
        "id": f.id,
        "name": f.name,
        "size": f.size,
        "rel_path": f.rel_path,
        "abs_path": abs_path,
        "kind": k,
        "kind_label": KIND_LABEL.get(k, "其他"),
        "previewable": k in PREVIEWABLE_KINDS,
        "source_type": f.source_type,
        "task_id": f.task_id,
        "created_by": f.creator.username if f.creator else "-",
        "created_at": f.created_at.isoformat(),
        "exists": (root / f.rel_path).exists(),
    }


@router.get("")
def list_files(
    source_type: str = "",
    kind: str = "",
    min_size: int | None = None,
    max_size: int | None = None,
    q: str = "",
    page: int = 1,
    page_size: int = 10,
    user: User = Depends(get_current_user),
    db: SASession = Depends(get_db),
):
    page, page_size = max(1, page), min(50, max(1, page_size))
    cond = list(_scope(user))
    if source_type:
        cond.append(FileItem.source_type == source_type)
    if kind and kind in KIND_EXTS or kind == "other":
        cond.append(_kind_cond(kind))
    if min_size is not None:
        cond.append(FileItem.size >= max(0, int(min_size)))
    if max_size is not None:
        cond.append(FileItem.size <= max(0, int(max_size)))
    if q:
        cond.append(or_(FileItem.name.contains(q), FileItem.rel_path.contains(q)))
    base = select(FileItem).where(*cond) if cond else select(FileItem)
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.scalars(base.order_by(FileItem.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    # 存储占用：usage 为当前筛选口径
    usage = db.scalar(select(func.sum(FileItem.size)).where(*cond)) if cond else db.scalar(select(func.sum(FileItem.size)))
    # 存储统计：按“当前用户可见范围”汇总（不随筛选变化），分别按类型与来源分组
    all_rows = db.execute(select(FileItem.name, FileItem.size, FileItem.source_type).where(*_scope(user))).all() if _scope(user) else db.execute(select(FileItem.name, FileItem.size, FileItem.source_type)).all()
    by_kind: dict[str, dict] = {}
    by_source: dict[str, dict] = {}
    scope_size = 0.0
    for name, size, st in all_rows:
        sz = float(size or 0)
        scope_size += sz
        k = kind_of(name)
        dk = by_kind.setdefault(k, {"kind": k, "label": KIND_LABEL.get(k, "其他"), "count": 0, "size": 0.0})
        dk["count"] += 1
        dk["size"] += sz
        ds = by_source.setdefault(st or "other", {"source_type": st or "other", "count": 0, "size": 0.0})
        ds["count"] += 1
        ds["size"] += sz
    order = ["image", "video", "audio", "archive", "doc", "other"]
    stats = {
        "scope_total": len(all_rows),
        "scope_size": scope_size,
        "by_kind": sorted(by_kind.values(), key=lambda x: order.index(x["kind"]) if x["kind"] in order else 99),
        "by_source": sorted(by_source.values(), key=lambda x: -x["size"]),
    }
    return ok({"total": total, "usage": usage or 0, "items": [_file_dict(f) for f in rows], "stats": stats})


def _get_owned(file_id: int, user: User, db: SASession, action: str) -> FileItem:
    f = db.get(FileItem, file_id)
    if not f:
        raise HTTPException(404, "文件不存在")
    if user.role.code != "super_admin" and f.created_by != user.id:
        raise HTTPException(403, f"无权{action}该文件")
    return f


@router.get("/{file_id}/preview")
def preview_file(file_id: int, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    """内联预览（图片/音视频等）：与下载相同的权限校验，浏览器可直接播放/显示。"""
    f = _get_owned(file_id, user, db, "预览")
    try:
        path = resolve_safe_path(str(_root()), f.rel_path)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not path.exists():
        raise HTTPException(404, "文件已被移动或删除")
    mt = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
    return FileResponse(path, media_type=mt, filename=sanitize_filename(f.name), content_disposition_type="inline")


@router.get("/{file_id}/download")
def download_file(file_id: int, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    f = _get_owned(file_id, user, db, "下载")
    try:
        path = resolve_safe_path(str(_root()), f.rel_path)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not path.exists():
        raise HTTPException(404, "文件已被移动或删除")
    # Starlette 1.x 已移除 as_attachment 参数，content_disposition_type 默认为 "attachment"
    return FileResponse(path, filename=sanitize_filename(f.name), content_disposition_type="attachment")


def _ticket_valid(token: str, file_id: int | None = None) -> DownloadTicket | None:
    """校验下载票据：存在、未过期；（可选）文件归属一致。"""
    from ..models import DownloadTicket
    from ..config import SessionLocal

    if not token:
        return None
    with SessionLocal() as s:
        t = s.get(DownloadTicket, token)
        if not t:
            return None
        exp = t.expires_at
        if exp.tzinfo is None:
            import datetime as _dt

            exp = exp.replace(tzinfo=_dt.timezone.utc)
        import datetime as _dt

        if exp < _dt.datetime.now(_dt.timezone.utc):
            return None
        if file_id is not None and t.file_id != file_id:
            return None
        return t


@router.post("/{file_id}/ticket")
def create_download_ticket(file_id: int, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    """签发短时下载票据：前端拿票据后通过浏览器原生 `<a href>` 直接下载（走浏览器下载器，不占前端内存、不被超时打断）。

    仅签发给有下载权限的登录用户；票 10 分钟有效。
    """
    f = _get_owned(file_id, user, db, "下载")
    try:
        path = resolve_safe_path(str(_root()), f.rel_path)
        if not path.exists():
            raise HTTPException(404, "文件已被移动或删除")
    except ValueError as e:
        raise HTTPException(400, str(e))

    import datetime as _dt
    import secrets

    from ..config import SessionLocal
    from ..models import DownloadTicket

    token = secrets.token_urlsafe(32)
    exp = _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(minutes=10)
    with SessionLocal() as s:
        s.add(DownloadTicket(token=token, file_id=f.id, user_id=user.id, expires_at=exp))
        # 顺带清理过期票据（避免表无限增长）
        try:
            s.query(DownloadTicket).filter(DownloadTicket.expires_at < _dt.datetime.now(_dt.timezone.utc)).delete(synchronize_session=False)
        except Exception:
            pass
        s.commit()
    return ok({"ticket": token, "expires_at": exp.isoformat(), "url": f"/api/files/download-by-ticket/{token}"})


@router.get("/download-by-ticket/{token}")
def download_by_ticket(token: str):
    """凭票据下载（浏览器原生下载入口，无需请求头鉴权）。

    票据由当前登录用户在前端领取；下载完成后票据保留至过期（支持断点/重放，10 分钟）。
    """
    t = _ticket_valid(token)
    if not t:
        raise HTTPException(401, "下载链接已失效，请回到文件库重新下载")
    from ..models import DownloadTicket
    from ..config import SessionLocal

    with SessionLocal() as s:
        tt = s.get(DownloadTicket, token)
        if not tt:
            raise HTTPException(401, "下载链接已失效，请回到文件库重新下载")
        file_id = tt.file_id
    from ..models import FileItem

    f = None
    with SessionLocal() as s:
        f = s.get(FileItem, file_id)
    if not f:
        raise HTTPException(404, "文件不存在")
    try:
        path = resolve_safe_path(str(_root()), f.rel_path)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not path.exists():
        raise HTTPException(404, "文件已被移动或删除")
    return FileResponse(path, filename=sanitize_filename(f.name), content_disposition_type="attachment")


@router.post("/batch-delete")
def batch_delete_files(body: dict, request: Request, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    """批量删除文件：逐条校验归属；无权限或不存在则跳过，删除失败计入 failed。"""
    raw_ids = (body or {}).get("ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        raise HTTPException(400, "请选择要删除的文件")
    ids: list[int] = []
    for v in raw_ids[:200]:
        try:
            ids.append(int(v))
        except Exception:
            continue
    if not ids:
        raise HTTPException(400, "文件 ID 不合法")
    root = _root()
    deleted, skipped, failed, deleted_ids, failed_items = 0, 0, 0, [], []
    for fid in ids:
        f = db.get(FileItem, fid)
        if not f:
            skipped += 1
            continue
        if user.role.code != "super_admin" and f.created_by != user.id:
            skipped += 1
            continue
        try:
            path = resolve_safe_path(str(root), f.rel_path)
            if path.exists():
                path.unlink()
        except Exception as e:
            failed += 1
            failed_items.append({"id": fid, "name": f.name, "reason": str(e)})
            continue
        db.delete(f)
        deleted += 1
        deleted_ids.append(fid)
    db.commit()
    detail = f"批量删除文件：成功 {deleted} 个，跳过 {skipped} 个，失败 {failed} 个"
    if deleted:
        write_op_log(module="file", action="batch_delete", obj=f"{deleted} files", user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail=detail)
    return ok({"deleted": deleted, "skipped": skipped, "failed": failed, "deleted_ids": deleted_ids, "failed_items": failed_items}, msg=detail)


@router.delete("/{file_id}")
def delete_file(file_id: int, request: Request, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    f = _get_owned(file_id, user, db, "删除")
    try:
        path = resolve_safe_path(str(_root()), f.rel_path)
        if path.exists():
            path.unlink()
    except ValueError as e:
        raise HTTPException(400, str(e))
    db.delete(f)
    db.commit()
    write_op_log(module="file", action="delete", obj=f.name, user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail=f"删除文件 {f.rel_path}")
    return ok(msg="文件已删除")
