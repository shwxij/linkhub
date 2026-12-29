# 解析路由：链接提取分类、B站/夸克/BT 解析、种子上传、任务创建
from __future__ import annotations

import json
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session as SASession

from ..config import DOWNLOAD_DIR, FFMPEG_PATH, YTDLP_PATH, ARIA2C_PATH, SessionLocal
from ..deps import get_client_ip, get_client_ua, get_current_user, get_db
from ..link_parser import extract_links, magnet_info
from ..models import ParseRecord, Task, User
from ..schemas import ParseConfirmReq, ParseReq
from ..security import decrypt_secret, sanitize_filename
from ..services import ok, write_op_log
from .. import scheduler

router = APIRouter(prefix="/api/parse", tags=["parse"])

TORRENT_MAX_SIZE = 20 * 1024 * 1024  # 20MB


@router.get("/env")
def env_check(user: User = Depends(get_current_user)):
    """依赖环境检查（前端提示安装指引）。

    运行时解析：云端若在启动后才自举成功 aria2c，这里也能如实反映（不写死模块加载时的值）。
    """
    from .. import config as _cfg

    aria2_path = getattr(_cfg, "ARIA2C_PATH", None) or _cfg.find_aria2c()
    if aria2_path and not getattr(_cfg, "ARIA2C_PATH", None):
        _cfg.ARIA2C_PATH = aria2_path
    return ok(
        {
            "ytdlp": bool(YTDLP_PATH),
            "aria2": bool(aria2_path),
            "ffmpeg": bool(FFMPEG_PATH),
        }
    )


@router.get("/aria2-diagnose")
def aria2_diagnose(user: User = Depends(get_current_user)):
    """仅超管：返回云端 aria2 自举诊断（平台/架构/镜像可达性/缺失动态库），便于如实定位问题。"""
    if user.role.code != "super_admin":
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="仅超级管理员可查看")
    from .. import aria2_bootstrap

    return ok(aria2_bootstrap.diagnose())


@router.post("/aria2-selftest")
def aria2_selftest(user: User = Depends(get_current_user)):
    """仅超管：在临时目录从零执行 aria2 安装流程（不动现有缓存），验证全新沙箱也可自举。"""
    if user.role.code != "super_admin":
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="仅超级管理员可执行")
    from .. import aria2_bootstrap

    return ok(aria2_bootstrap.selftest())


@router.get("/history")
def parse_history(user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    """解析历史与最近解析过的链接（按当前登录用户隔离，仅返回本人记录）。

    返回：
    - history: 最近 20 条解析记录（时间、来源、原始输入摘要、链接计数、可复用的链接）
    - links: 从最近解析记录中提取并去重后的链接（最近优先，最多 30 条），供解析页“最近解析过的链接”点击复用
    """
    from ..link_parser import classify_link

    rows = db.scalars(
        select(ParseRecord)
        .where(ParseRecord.created_by == user.id)
        .order_by(ParseRecord.created_at.desc())
        .limit(20)
    ).all()
    history = []
    links: list[dict] = []
    seen: set[str] = set()
    for r in rows:
        raw = (r.raw_input or "").strip()
        found = extract_links(raw)["links"] if raw else []
        # 单条链接直接解析的记录（B站/夸克）：raw_input 本身是分享链接，即使 extract_links 未识别也补入
        if raw.startswith(("http://", "https://")) and not any(x.get("url") == raw for x in found):
            okc, typ, _ = classify_link(raw)
            if okc:
                found = [{"type": typ, "url": raw}] + found
        history.append(
            {
                "id": r.id,
                "time": r.created_at.isoformat(),
                "source_type": r.source_type,
                "raw_input": raw[:500],
                "links_found": r.links_found,
                "links_valid": r.links_valid,
                "links_unknown": r.links_unknown,
                "links": [{"type": x.get("type"), "url": x.get("url")} for x in found][:30],
            }
        )
        for x in found:
            u = x.get("url")
            if not u or u in seen:
                continue
            seen.add(u)
            links.append({"type": x.get("type"), "url": u, "time": r.created_at.isoformat(), "parse_id": r.id})
    return ok({"history": history, "links": links[:30]})


@router.post("/extract")
def parse_text(req: ParseReq, request: Request, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    r = extract_links(req.text)
    db.add(
        ParseRecord(
            source_type="mixed",
            raw_input=req.text[:2000],
            links_found=r["count"],
            links_valid=r["valid"],
            links_unknown=r["unknown"],
            result=json.dumps({"valid": r["valid"], "unknown": r["unknown"]}, ensure_ascii=False),
            created_by=user.id,
        )
    )
    db.commit()
    if r["count"] == 0:
        return ok({"links": [], "count": 0, "msg": "未从文本中提取到任何链接"}, msg="未提取到链接")
    write_op_log(module="parse", action="parse_links", obj="text", user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail=f"发现 {r['count']} 条，有效 {r['valid']}，未知 {r['unknown']}")
    return ok(r)


@router.post("/bilibili")
def parse_bilibili(body: dict, request: Request, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    url = (body or {}).get("url", "")
    if not url:
        raise HTTPException(400, "缺少 url")
    from ..adapters import bilibili
    from ..cookie_store import resolve_cookie

    # 用户个人 Cookie 优先；未配置时，若超管开启共享则回退到平台共享 Cookie
    cookie, cookie_source = resolve_cookie("bili", user)
    try:
        data = bilibili.probe(url, cookie=cookie)
        data["has_cookie"] = bool(cookie)
        data["cookie_source"] = cookie_source
        data["url"] = url
        db.add(ParseRecord(source_type="bilibili", raw_input=url[:2000], links_found=1, links_valid=1, result=json.dumps({"title": data.get("title")}, ensure_ascii=False), created_by=user.id))
        db.commit()
        write_op_log(module="parse", action="probe_bilibili", obj=url[:200], user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail=f"解析成功：{data.get('title')}")
        return ok(data)
    except bilibili.BiliAdapterError as e:
        write_op_log(module="parse", action="probe_bilibili", obj=url[:200], result="failure", user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail=str(e))
        raise HTTPException(400, str(e))


@router.post("/douyin")
def parse_douyin(body: dict, request: Request, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    """抖音链接解析：短链 / 分享页 / 作品页。返回标题、作者、无水印视频清晰度档位或图集无水印原图列表。"""
    url = (body or {}).get("url", "")
    if not url:
        raise HTTPException(400, "缺少 url")
    from ..adapters import douyin
    from ..cookie_store import resolve_cookie

    cookie, cookie_source = resolve_cookie("douyin", user)
    try:
        data = douyin.probe(url, cookie=cookie)
        data["has_cookie"] = bool(cookie)
        data["cookie_source"] = cookie_source
        data["url"] = url
        rec = {
            "title": data.get("title"),
            "is_note": data.get("is_note"),
            "image_count": data.get("image_count"),
            "qualities": [q.get("id") for q in (data.get("qualities") or [])],
            "aweme_id": data.get("aweme_id"),
        }
        db.add(ParseRecord(source_type="douyin", raw_input=url[:2000], links_found=1, links_valid=1, result=json.dumps(rec, ensure_ascii=False), created_by=user.id))
        db.commit()
        write_op_log(module="parse", action="probe_douyin", obj=url[:200], user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail=f"解析成功：{data.get('title')}（{'图集 ' + str(data.get('image_count')) + ' 张' if data.get('is_note') else '视频 ' + str(len(data.get('qualities') or [])) + ' 档'}）")
        return ok(data)
    except douyin.DouyinAdapterError as e:
        write_op_log(module="parse", action="probe_douyin", obj=url[:200], result="failure", user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail=f"[{e.code}] {e.message}")
        # 明确状态返回，不伪装成功
        raise HTTPException(400, f"[{e.code}] {e.message}")


@router.post("/sph")
def parse_sph(body: dict, request: Request, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    """微信视频号分享链接解析：仅支持 https://weixin.qq.com/sph/<id>（可夹在分享文案中）。

    返回标题/描述/作者/封面/时长/清晰度档位；不下发视频直链（直链有时效，下载阶段会重新解析）。
    需要用户在设置中保存个人「视频号 Cookie」（腾讯元宝 yuanbao.tencent.com 登录 Cookie）。
    """
    raw = str((body or {}).get("url") or (body or {}).get("text") or "")
    if not raw.strip():
        raise HTTPException(400, "缺少 url")
    from ..adapters import sph
    from ..cookie_store import resolve_cookie

    cookie, cookie_source = resolve_cookie("wechat", user)
    try:
        share_url = sph.normalize_share_link(raw)
        data = sph.probe(share_url, cookie=cookie)
        data["has_cookie"] = bool(cookie)
        data["cookie_source"] = cookie_source
        data["has_playable"] = bool(data.get("qualities"))
        data["url"] = share_url
        data["raw_input"] = raw[:2000]
        rec = {
            "title": data.get("title"),
            "uploader": data.get("uploader"),
            "duration": data.get("duration"),
            "qualities": [q.get("id") for q in (data.get("qualities") or [])],
            "has_playable": bool(data.get("qualities")),
            "share_url": share_url,
        }
        db.add(ParseRecord(source_type="sph", raw_input=share_url, links_found=1, links_valid=1, result=json.dumps(rec, ensure_ascii=False), created_by=user.id))
        db.commit()
        detail = (
            f"解析成功：{data.get('title')}（视频 {len(data.get('qualities') or [])} 档）"
            if data.get("qualities")
            else f"仅公开基础信息：{data.get('title')}（未取得视频流，需更新元宝 Cookie）"
        )
        write_op_log(module="parse", action="probe_sph", obj=share_url[:200], user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail=detail)
        return ok(data)
    except sph.SphAdapterError as e:
        write_op_log(module="parse", action="probe_sph", obj=raw[:200], result="failure", user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail=f"[{e.code}] {e.message}")
        # 明确状态返回，不伪装成功；凭证类错误文案与规格一致
        raise HTTPException(400, f"[{e.code}] {e.message}")


@router.post("/quark")
def parse_quark(body: dict, request: Request, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    url = (body or {}).get("url", "")
    if not url:
        raise HTTPException(400, "缺少 url")
    from ..adapters import quark
    from ..cookie_store import resolve_cookie

    cookie, cookie_source = resolve_cookie("quark", user)
    try:
        data = quark.probe(url, cookie=cookie)
        data["cookie_source"] = cookie_source
        db.add(ParseRecord(source_type="quark", raw_input=url[:2000], links_found=1, links_valid=1, result=json.dumps({"files": data.get("file_count"), "folders": data.get("folder_count"), "size": data.get("total_size"), "title": data.get("share_title")}, ensure_ascii=False), created_by=user.id))
        db.commit()
        write_op_log(module="parse", action="probe_quark", obj=url[:200], user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail=f"解析文件 {data.get('file_count')} 个（文件夹 {data.get('folder_count')} 个），共 {data.get('total_size')} 字节")
        return ok(data)
    except quark.QuarkAdapterError as e:
        write_op_log(module="parse", action="probe_quark", obj=url[:200], result="failure", user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail=f"[{e.code}] {e.message}")
        # 明确状态返回，不伪装成功
        raise HTTPException(400, f"[{e.code}] {e.message}")


@router.post("/bt/metadata")
def parse_bt_metadata(body: dict, request: Request, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    """磁力元数据预获取：两阶段（bt-metadata-only 保存 .torrent → 读取文件列表）。可取消。"""
    magnet = (body or {}).get("magnet", "")
    if not magnet.startswith("magnet:"):
        raise HTTPException(400, "不是有效的磁力链接")
    from ..adapters import bt

    try:
        bt.ensure_aria2_running()
        r = bt.fetch_metadata(magnet, str(DOWNLOAD_DIR / ".metadata"), timeout=25.0)
        if r.get("pending"):
            # 超时：返回元数据 gid，允许取消
            return ok({"status": "metadata_pending", "gid": r.get("gid"), "btih": r.get("infohash"), "name": r.get("name"), "msg": "正在获取元数据（可取消，或直接创建任务由下载器继续获取）"})
        info = magnet_info(magnet)
        return ok({
            "name": r["name"],
            "btih": r["infohash"] or info["btih"],
            "total_size": r["total_size"],
            "files": r["files"],
            "torrent_path": r.get("torrent_path"),
        })
    except bt.BTAdapterError as e:
        raise HTTPException(400, str(e))


@router.post("/bt/cancel_metadata")
def cancel_bt_metadata(body: dict, user: User = Depends(get_current_user)):
    gid = (body or {}).get("gid", "")
    if gid:
        from ..adapters import bt

        try:
            bt.remove_download_files(gid)
        except Exception:
            pass
    return ok(msg="已取消元数据获取")


@router.post("/bt/torrent")
async def upload_torrent(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
):
    """上传 .torrent 文件（限类型与大小）。"""
    if not file.filename or not file.filename.lower().endswith(".torrent"):
        raise HTTPException(400, "仅支持 .torrent 文件")
    # 读取内容校验
    content = await file.read()
    if len(content) > TORRENT_MAX_SIZE:
        raise HTTPException(400, f"种子文件超过 {TORRENT_MAX_SIZE // 1024 // 1024}MB 限制")
    if not content.startswith(b"d"):  # bencode 字典开头
        raise HTTPException(400, "文件内容不是有效的 torrent（bencode）格式")
    # 保存
    tdir = DOWNLOAD_DIR / ".torrents"
    tdir.mkdir(parents=True, exist_ok=True)
    safe_name = sanitize_filename(file.filename) or f"torrent-{uuid.uuid4().hex[:8]}.torrent"
    # 重名自动加序号
    target = tdir / safe_name
    n = 1
    while target.exists():
        target = tdir / f"{Path(safe_name).stem} ({n}).torrent"
        n += 1
    target.write_bytes(content)
    # 解析种子元数据
    from ..adapters import bt

    try:
        bt.ensure_aria2_running()
        gid = bt.add_torrent_file(str(target), str(DOWNLOAD_DIR / ".metadata"))
        import time

        deadline = time.time() + 10
        st = None
        while time.time() < deadline:
            st = bt.status(gid)
            if not st["metadata_pending"]:
                break
            time.sleep(0.5)
        files = []
        name = safe_name
        total = 0
        if st and not st["metadata_pending"]:
            files = [{"index": f["index"], "name": Path(f["path"]).name, "size": f["length"]} for f in st["files"] if not f["path"].endswith(".aria2")]
            name = st.get("name") or safe_name
            total = st["total"]
        bt.remove(gid)
        return ok({"torrent_path": str(target), "name": name, "total_size": total, "files": files})
    except bt.BTAdapterError as e:
        raise HTTPException(400, str(e))


@router.post("/confirm")
def confirm_create(body: list[ParseConfirmReq], request: Request, user: User = Depends(get_current_user), db: SASession = Depends(get_db)):
    """解析确认后创建任务（支持批量）。同链接进行中任务提示重复。"""
    created = []
    skipped = []
    for item in body:
        # 视频号：先规范化分享链接，再进入重复检查/建任务（重复比对使用规范化后的链接）
        if item.source_type == "sph":
            from ..adapters import sph as _sph

            try:
                share_url = _sph.normalize_share_link(item.source_url)
            except _sph.SphAdapterError as e:
                skipped.append({"url": item.source_url, "reason": f"[{e.code}] {e.message}"})
                continue
            item = item.model_copy(update={"source_url": share_url})
        # 重复检查：同 URL 且状态为活跃态（普通用户仅与自己的任务比对，避免跨用户信息泄露）
        dup_cond = [
            Task.source_url == item.source_url,
            Task.status.in_(["pending_parse", "parsing", "awaiting_confirm", "queued", "downloading", "paused"]),
        ]
        if user.role.code != "super_admin":
            dup_cond.append(Task.created_by == user.id)
        active = db.scalars(select(Task).where(*dup_cond)).first()
        if active:
            skipped.append({"url": item.source_url, "reason": f"已有进行中任务 {active.task_no}"})
            continue
        # 磁盘空间检查
        need = float(item.options.get("total_size") or 0)
        is_ok, reason = scheduler.check_disk_space(need)
        if not is_ok:
            # 站内通知：磁盘空间不足提示
            from ..models import Notification

            db.add(Notification(user_id=user.id, title="磁盘空间不足", content=f"无法创建任务：{reason}", level="warning"))
            db.commit()
            skipped.append({"url": item.source_url, "reason": reason})
            continue
        t = Task(
            source_type=item.source_type,
            source_url=item.source_url,
            title=item.title,
            status="queued",
            options=item.options or {},
            total_size=need,
            created_by=user.id,
        )
        # B站任务：记录解析阶段采用的证书校验模式（云端/容器可能需系统 CA 库），供下载阶段复用
        if item.source_type == "bilibili":
            from ..adapters import bilibili as _bili

            opts = dict(t.options or {})
            if "use_system_certs" not in opts:
                opts["use_system_certs"] = _bili.using_system_certs()
            t.options = opts
        # 抖音任务：解析阶段记录的档位/作品信息保留在 options；补充 aweme_id（若缺失由下载阶段重新解析）
        if item.source_type == "douyin":
            opts = dict(t.options or {})
            if not opts.get("aweme_id"):
                from ..adapters import douyin as _dy

                aid = _dy._extract_aweme_id(item.source_url)
                if aid:
                    opts["aweme_id"] = aid
            t.options = opts
        # 视频号任务：options 至少保存分享链接与清晰度；视频直链有时效，下载阶段会重新解析，绝不保存/复用预览直链
        if item.source_type == "sph":
            opts = dict(t.options or {})
            opts["share_url"] = item.source_url
            opts["quality_id"] = str(opts.get("quality_id") or "h264")
            opts.pop("video_url", None)
            opts.pop("playable_url", None)
            opts.pop("token", None)
            opts.pop("eid", None)
            t.options = opts
        # BT 任务：补齐 btih 与已缓存的 torrent 路径（若解析阶段已保存）
        if item.source_type == "bt":
            opts = dict(t.options or {})
            info = magnet_info(item.source_url) if item.source_url.startswith("magnet:") else {"btih": ""}
            if info.get("btih") and not opts.get("btih"):
                opts["btih"] = info["btih"]
            cached = DOWNLOAD_DIR / ".metadata" / f"{(opts.get('btih') or '').lower()}.torrent"
            if cached.exists() and not opts.get("torrent_path"):
                opts["torrent_path"] = str(cached)
            t.options = opts
        db.add(t)
        db.flush()
        t.task_no = t.id.replace("T-", "")  # 任务号取自唯一 ID
        db.commit()
        created.append({"id": t.id, "task_no": t.task_no, "url": item.source_url, "title": t.title})
        write_op_log(module="task", action="create", obj=t.task_no, user=user, ip=get_client_ip(request), ua=get_client_ua(request), detail=f"创建 {item.source_type} 任务：{(item.title or item.source_url)[:80]}")
    return ok({"created": created, "skipped": skipped}, msg=f"创建 {len(created)} 个任务，跳过 {len(skipped)} 个")
