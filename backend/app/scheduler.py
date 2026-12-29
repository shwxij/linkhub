# 下载任务调度器：队列、并发控制、状态机流转、进度上报、重启恢复、后台自动清理
from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
import subprocess
import threading
import time
from pathlib import Path

from sqlalchemy import delete as sa_delete
from sqlalchemy import select

from .config import DOWNLOAD_DIR, FFMPEG_PATH, SessionLocal
from .models import ALLOWED_TRANSITIONS, FileItem, Notification, Task, TaskFile, User
from .security import decrypt_secret, encrypt_secret, sanitize_filename

# 全局运行时
_tasks_lock = threading.RLock()
_running: dict[str, dict] = {}  # task_id -> {proc/gid, thread, cancel}
_stop = threading.Event()

MAX_CONCURRENT = 2  # 由设置动态覆盖


class TaskError(Exception):
    pass


def _as_utc(d: dt.datetime | None) -> dt.datetime | None:
    """SQLite 读回的时间可能是 naive（本地/UTC），统一转为 UTC aware，避免与 aware mtime 比较时抛 TypeError。"""
    if d is None:
        return None
    if d.tzinfo is None:
        return d.replace(tzinfo=dt.timezone.utc)
    return d


def transition(task: Task, new_status: str) -> bool:
    """严格状态机流转，非法流转抛异常。"""
    if new_status not in ALLOWED_TRANSITIONS.get(task.status, []):
        raise TaskError(f"非法状态流转: {task.status} -> {new_status}")
    task.status = new_status
    return True


# ---------- 任务内每文件进度 ----------
def _set_task_files(task_id: str, items: list[dict], *, replace: bool = True) -> None:
    """写入/更新任务内每文件进度（独立会话，失败不影响主流程）。

    items: [{"idx": int, "name": str, "size": float, "completed": float, "selected": bool, "status": str}]
    replace=True 时以本次清单为准（删除不在本次清单中的旧行，其余按 idx upsert，保持行 id 稳定）；否则仅按 idx 增量 upsert。
    """
    if not task_id:
        return
    try:
        with SessionLocal() as db:
            existing = {tf.idx: tf for tf in db.scalars(select(TaskFile).where(TaskFile.task_id == task_id)).all()}
            want_idx = {int(it.get("idx") or 0) for it in items}
            if replace:
                for idx, row in list(existing.items()):
                    if idx not in want_idx:
                        db.delete(row)
                if not items:
                    db.commit()
                    return
            for it in items:
                idx = int(it.get("idx") or 0)
                name = str(it.get("name") or "")[:512]
                size = float(it.get("size") or 0)
                completed = float(it.get("completed") or 0)
                if size > 0:
                    completed = max(0.0, min(completed, size))
                selected = bool(it.get("selected", True))
                st = str(it.get("status") or "")
                if not st:
                    if not selected:
                        st = "skipped"
                    elif size > 0 and completed >= size:
                        st = "completed"
                    elif completed > 0:
                        st = "downloading"
                    else:
                        st = "pending"
                row = existing.get(idx)
                if row is None:
                    row = TaskFile(task_id=task_id, idx=idx)
                    db.add(row)
                    existing[idx] = row
                if name:
                    row.name = name
                if size > 0:
                    row.size = size
                row.completed = completed
                row.selected = selected
                row.status = st
            db.commit()
    except Exception:
        pass


def _task_files_for(task_id: str) -> list[dict]:
    with SessionLocal() as db:
        rows = db.scalars(select(TaskFile).where(TaskFile.task_id == task_id).order_by(TaskFile.idx)).all()
        return [
            {
                "index": r.idx,
                "name": r.name,
                "size": r.size,
                "completed": r.completed,
                "selected": r.selected,
                "status": r.status,
                "progress": round(min(100.0, r.completed * 100.0 / r.size), 1) if r.size > 0 else (100.0 if r.status == "completed" else 0.0),
                "done": r.status == "completed" or (r.size > 0 and r.completed >= r.size),
            }
            for r in rows
        ]


def _eta_seconds(total_size: float, downloaded_size: float, speed: float) -> float | None:
    """预计剩余时间（秒）：仅在下载中且速度 > 0 时计算；无法计算返回 None。"""
    try:
        total = float(total_size or 0)
        done = float(downloaded_size or 0)
        sp = float(speed or 0)
    except Exception:
        return None
    if total <= 0 or sp <= 0:
        return None
    remain = max(0.0, total - done)
    return round(remain / sp, 1)


# ---------- 设置读取 ----------
DEFAULT_SETTINGS = {
    "download_root": str(DOWNLOAD_DIR),
    "max_concurrent": 2,
    "speed_limit_per_task": 0,
    "retention_days": 30,
}


def get_settings() -> dict:
    """读取全局设置；未保存过或缺失字段时回退到默认值（避免前端出现空配置）。"""
    from .models import Setting  # 延迟导入避免循环

    with SessionLocal() as db:
        obj = db.get(Setting, "global")
        stored = json.loads(obj.value) if obj else {}
    cfg = dict(DEFAULT_SETTINGS)
    if isinstance(stored, dict):
        cfg.update({k: v for k, v in stored.items() if v is not None})
    # 下载根目录容错：数据库可能由其他机器/系统迁移而来（如 Windows 路径在 Linux 云环境不存在），
    # 此类失效路径自动回退到当前环境默认下载目录，避免仪表盘/设置接口 500。
    try:
        root = Path(str(cfg.get("download_root") or "")).expanduser()
        if not str(cfg.get("download_root") or "").strip() or not root.is_dir():
            cfg["download_root"] = str(DOWNLOAD_DIR)
    except Exception:
        cfg["download_root"] = str(DOWNLOAD_DIR)
    return cfg


def save_settings(data: dict) -> None:
    from .models import Setting

    with SessionLocal() as db:
        obj = db.get(Setting, "global")
        if obj:
            obj.value = json.dumps(data, ensure_ascii=False)
        else:
            db.add(Setting(key="global", value=json.dumps(data, ensure_ascii=False)))
        db.commit()


# ---------- 调度循环 ----------
def scheduler_loop() -> None:
    """后台线程：公平轮转调度（先来先服务），按 max_concurrent 并发。"""
    while not _stop.is_set():
        try:
            _tick()
        except Exception:
            import traceback

            traceback.print_exc()
        time.sleep(2)


def _tick() -> None:
    global MAX_CONCURRENT
    with SessionLocal() as db:
        cfg = get_settings()
        MAX_CONCURRENT = int(cfg.get("max_concurrent", 2))
    with _tasks_lock:
        running = sum(1 for v in _running.values() if v.get("alive"))
        if running >= MAX_CONCURRENT:
            auto_purge_tick()
            return
    # 公平调度：FIFO（按创建时间）
    with SessionLocal() as db:
        rows = db.scalars(
            select(Task).where(Task.status == "queued").order_by(Task.created_at).limit(MAX_CONCURRENT - running)
        ).all()
        for t in rows:
            with _tasks_lock:
                if t.id in _running and _running[t.id].get("alive"):
                    continue
            print(f"[scheduler] 启动任务 {t.id} ({t.source_type})", flush=True)
            _start_task(t.id)
    # 后台自动清理：周期到期则执行一次（异常不影响调度）
    auto_purge_tick()


def _start_task(task_id: str) -> None:
    import uuid

    run_id = uuid.uuid4().hex
    th = threading.Thread(target=_run_task, args=(task_id, run_id), daemon=True, name=f"task-{task_id}")
    with _tasks_lock:
        _running[task_id] = {"thread": th, "alive": True, "run_id": run_id, "files": []}
    th.start()


def _is_current_run(task_id: str, run_id: str) -> bool:
    """该 run_id 是否仍是任务当前有效的执行实例（暂停/取消/重试后旧线程立即失效）。"""
    with _tasks_lock:
        h = _running.get(task_id)
        return bool(h and h.get("alive") and h.get("run_id") == run_id)


def _run_task(task_id: str, run_id: str = "") -> None:
    """在独立线程中执行一个下载任务。"""
    from .adapters import bt as bt_adapter

    proc = None
    gid = None
    try:
        with SessionLocal() as db:
            task = db.get(Task, task_id)
            if not task:
                return
            if task.status not in ("queued",):
                return  # 已被取消/暂停
            if not _is_current_run(task_id, run_id):
                return
            task.status = "downloading"
            task.started_at = dt.datetime.now(dt.timezone.utc)
            task.error = None
            db.commit()
            cfg = get_settings()
            speed_limit = int(cfg.get("speed_limit_per_task", 0) or 0)
            root = cfg.get("download_root") or str(DOWNLOAD_DIR)
            source_type = task.source_type
            url = task.source_url
            options = task.options or {}
            creator_id = task.created_by
            creator = db.get(User, creator_id)
            # Cookie 解析：创建者个人 Cookie 优先；未配置时若超管开启「平台共享 Cookie」则回退共享（让其他用户也能直接下载）
            bili_cookie = None
            quark_cookie = None
            douyin_cookie = None
            wechat_cookie = None
            try:
                from .cookie_store import resolve_cookie

                if source_type == "bilibili":
                    bili_cookie, _cs = resolve_cookie("bili", creator)
                elif source_type == "quark":
                    quark_cookie, _cs = resolve_cookie("quark", creator)
                elif source_type == "douyin":
                    douyin_cookie, _cs = resolve_cookie("douyin", creator)
                elif source_type == "sph":
                    # 视频号：使用任务创建者的个人「视频号 Cookie」（腾讯元宝登录 Cookie，Fernet 加密存储）
                    wechat_cookie, _cs = resolve_cookie("wechat", creator)
            except Exception:
                bili_cookie = quark_cookie = douyin_cookie = None
                wechat_cookie = None

        if source_type == "bilibili":
            from .adapters import bilibili

            dl_dir = Path(root) / "bilibili"
            dl_dir.mkdir(parents=True, exist_ok=True)

            def _spawn_bili(use_sys: bool):
                args = bilibili.build_download_args(
                    url,
                    quality_id=options.get("quality_id"),
                    audio_only=options.get("audio_only", False),
                    cookie=bili_cookie,
                    download_dir=str(dl_dir),
                    speed_limit_kbps=speed_limit,
                    subtitle_lang=options.get("subtitle_lang"),
                    use_system_certs=use_sys,
                )
                return subprocess.Popen(
                    args,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    cwd=str(dl_dir),
                    env=bilibili.subprocess_env(),
                )

            # 证书模式：优先任务记录 → 持久化偏好；默认优先系统 CA 库（云端/容器下 certifi 常过期），
            # 若因系统库不可用失败再回退 yt-dlp 内置 certifi 重试一次。
            use_sys = options.get("use_system_certs")
            if use_sys is None:
                use_sys = bilibili.using_system_certs()
            proc = _spawn_bili(bool(use_sys))
            with _tasks_lock:
                _running[task_id]["proc"] = proc
            ok_done = _monitor_ytdlp(task_id, proc, run_id)
            if ok_done is False:
                # 下载因证书校验失败 → 换另一种 CA 来源重试一次（系统库 ⇄ certifi），仍做完整 TLS 校验
                with _tasks_lock:
                    h = _running.get(task_id) or {}
                    alive = bool(h.get("alive")) and (not run_id or h.get("run_id") == run_id)
                    err = h.get("last_err") or ""
                if alive and bilibili._is_cert_error(err):
                    bilibili.set_use_system_certs(not use_sys)
                    # 重试前把任务状态恢复为 downloading（首次失败已 transition 为 failed）
                    with SessionLocal() as db:
                        tt = db.get(Task, task_id)
                        if tt is not None and tt.status == "failed":
                            tt.status = "downloading"
                            tt.error = None
                            tt.progress = 0
                            tt.downloaded_size = 0
                            db.commit()
                    with _tasks_lock:
                        h = _running.get(task_id)
                        if h is not None:
                            h["alive"] = True
                            if run_id:
                                h["run_id"] = run_id
                            h.setdefault("files", []).clear()
                    proc = _spawn_bili(not use_sys)
                    with _tasks_lock:
                        _running[task_id]["proc"] = proc
                    _monitor_ytdlp(task_id, proc, run_id)
        elif source_type == "bt":
            bt_dir = Path(root) / "bt"
            bt_dir.mkdir(parents=True, exist_ok=True)
            # 重启接管：优先复用任务持久化的 gid，其次按 infoHash 在 aria2 中查找
            # 仅接受仍可继续的 gid（active/waiting/paused/complete）；removed/error 等已终止结果不可接管，
            # 否则新任务会被立即判定为“任务被 aria2 移除”而失败
            _takeover_ok = {"active", "waiting", "paused", "complete"}
            existing_gid = options.get("aria2_gid")
            existing = bt_adapter.status_by_gid_or_none(existing_gid) if existing_gid else None
            if existing is not None and existing.get("status") not in _takeover_ok:
                existing = None
            if existing is None:
                ih = (options.get("btih") or "").lower()
                if not ih and url:
                    try:
                        from .link_parser import magnet_info

                        ih = magnet_info(url)["btih"].lower()
                    except Exception:
                        ih = ""
                if ih:
                    existing_gid = bt_adapter.find_gid_by_infohash(ih)
                    existing = bt_adapter.status_by_gid_or_none(existing_gid) if existing_gid else None
                    if existing is not None and existing.get("status") not in _takeover_ok:
                        existing = None
            if existing is not None:
                gid = existing["gid"]
                # 接管已有 gid：记录回任务 options，便于后续取消清理
                with SessionLocal() as db:
                    t = db.get(Task, task_id)
                    opts = dict(t.options or {})
                    if opts.get("aria2_gid") != gid:
                        opts["aria2_gid"] = gid
                        t.options = opts
                        db.commit()
                if existing["status"] == "paused":
                    bt_adapter.unpause(gid)
            elif options.get("torrent_path") and Path(options["torrent_path"]).exists():
                # 优先使用已缓存的 .torrent（解析阶段获取的元数据），下载更可靠
                gid = bt_adapter.add_torrent_file(options["torrent_path"], str(bt_dir), speed_limit_kbps=speed_limit, infohash=options.get("btih") or "")
            else:
                # 磁链直接下载：aria2 会自动完成 元数据获取 → 真实下载 的切换（followedBy）
                ih = (options.get("btih") or "").lower()
                cached_torrent = Path(root) / ".metadata" / f"{ih}.torrent" if ih else None
                if cached_torrent and cached_torrent.exists():
                    gid = bt_adapter.add_torrent_file(str(cached_torrent), str(bt_dir), speed_limit_kbps=speed_limit, infohash=ih)
                else:
                    gid = bt_adapter.add_magnet(url, str(bt_dir), speed_limit_kbps=speed_limit, infohash=ih)
            # 持久化 gid（取消/重启恢复用）
            with SessionLocal() as db:
                t = db.get(Task, task_id)
                opts = dict(t.options or {})
                if opts.get("aria2_gid") != gid:
                    opts["aria2_gid"] = gid
                    t.options = opts
                    db.commit()
            if options.get("file_indices"):
                bt_adapter.select_files(gid, options["file_indices"])
            with _tasks_lock:
                _running[task_id]["gid"] = gid
            _monitor_aria2(task_id, gid, run_id)
        elif source_type == "quark":
            # 夸克真实下载：登录 Cookie → 转存到网盘临时目录 → 取下载直链 → 带 Cookie 流式下载 → 清理临时目录
            # 任何一步失败都如实标记 failed 并写明原因（不伪造成功）；暂停/取消通过 _is_current_run 失效立即中止。
            _run_quark_task(task_id, run_id, url, options, quark_cookie, Path(root), speed_limit)
            return
        elif source_type == "douyin":
            # 抖音真实下载：SSR 解析元数据 → 无水印视频流（按清晰度档位 ratio）或图集无水印原图逐张下载到 root/douyin
            # 任何一步失败都如实标记 failed 并写明原因（不伪造成功）；暂停/取消通过 _is_current_run 失效立即中止。
            _run_douyin_task(task_id, run_id, url, options, douyin_cookie, Path(root), speed_limit)
            return
        elif source_type == "sph":
            # 视频号真实下载：下载开始时重新解析拿最新直链 → Chrome UA + Referer 流式下载到 root/sph
            # 任何一步失败都如实标记 failed 并写明原因（不伪造成功）；暂停/取消通过 _is_current_run 失效立即中止。
            _run_sph_task(task_id, run_id, url, options, wechat_cookie, Path(root), speed_limit)
            return
        else:
            raise TaskError(f"未知类型 {source_type}")
    except Exception as e:
        if not _is_current_run(task_id, run_id):
            return  # 旧执行实例（已暂停/取消/被新一轮接管）不再回写状态
        msg = str(e)
        with SessionLocal() as db:
            task = db.get(Task, task_id)
            if task and task.status in ("downloading", "queued"):
                try:
                    transition(task, "failed")
                except TaskError:
                    task.status = "failed"
                task.error = msg[:2000]
                db.commit()
        _notify(task_id, "error", "任务失败", msg[:200])
    finally:
        with _tasks_lock:
            h = _running.get(task_id)
            # 仅当仍是同一执行实例时才标记退出，避免旧线程覆盖新实例（暂停→继续 后重新拉起）的句柄
            if h is not None and (not run_id or h.get("run_id") == run_id):
                h["alive"] = False


def _monitor_ytdlp(task_id: str, proc: subprocess.Popen, run_id: str = "") -> None:
    """逐行读取 yt-dlp 输出更新进度；进程结束判定成败。"""
    from .adapters import bilibili as bili

    last_update = 0.0
    title = None
    produced: list[Path] = []  # 记录 yt-dlp 输出的最终产物路径（合并/转码后）
    last_err = ""  # 最近一条 yt-dlp 错误行（失败时写入 task.error 便于定位）
    _err_mark = ("ERROR:", "Error:", "[error]", "Traceback (most recent call last)", "ffmpeg", "ffprobe", "Transcode", "Postprocessing")
    for raw_line in proc.stdout:
        # yt-dlp 在 Windows 下可能以 GBK 写管道（即便设置了 UTF-8 环境变量也兜底解码），
        # 否则中文标题的 Merger/ExtractAudio 路径会变成乱码导致产物无法登记文件库
        line = bili.decode_output(raw_line).rstrip()
        if any(k in line for k in _err_mark):
            last_err = line.strip()
        # 旧执行实例（已被暂停/取消/重新拉起）立即退出，不再写状态
        if run_id and not _is_current_run(task_id, run_id):
            try:
                if proc.poll() is None:
                    proc.kill()
            except Exception:
                pass
            return
        # 记录标题（从输出中提取目标文件名）
        m = re.search(r"\[download\] Destination: (.+)$", line)
        if m:
            title = Path(m.group(1)).name
            # 记录本任务实际创建/写入的目标文件（含分片流文件，如 xxx.f30080.mp4），供取消时精确清理
            with _tasks_lock:
                h = _running.get(task_id)
                if h is not None:
                    h.setdefault("files", []).append(Path(m.group(1)))
        # 精确产物：Merger / ExtractAudio / 已存在跳过
        m3 = re.search(r"\[Merger\] Merging formats into \"(.+)\"$", line)
        if m3:
            produced = [Path(m3.group(1))]
        m4 = re.search(r"\[ExtractAudio\] Destination: (.+)$", line)
        if m4:
            produced = [Path(m4.group(1))]
        m5 = re.search(r"\[download\] (.+) has already been downloaded$", line)
        if m5 and not produced:
            produced = [Path(m5.group(1))]
        prog = bili.probe_progress_callback(line)
        now = time.time()
        if (prog or title) and now - last_update > 0.8:
            last_update = now
            with SessionLocal() as db:
                t = db.get(Task, task_id)
                if t is None:
                    continue
                if t.status == "cancelled":
                    proc.kill()
                    return
                if t.status == "paused":
                    proc.kill()
                    return
                if prog:
                    t.progress = min(100.0, prog["pct"])
                    t.speed = prog["speed"]
                    t.total_size = prog.get("total") or t.total_size
                    t.downloaded_size = prog.get("total", 0) * prog["pct"] / 100
                if title and not produced:
                    t.file_name = sanitize_filename(title or "video")
                db.commit()
                _fname = sanitize_filename(title or t.file_name or "video")
                _set_task_files(
                    task_id,
                    [{"idx": 0, "name": _fname, "size": t.total_size, "completed": t.downloaded_size, "selected": True, "status": "downloading" if t.status == "downloading" else ""}],
                    replace=False,
                )
    rc = proc.wait()
    with _tasks_lock:
        h = _running.get(task_id)
        if h is not None:
            h["last_err"] = last_err
    if rc != 0 and last_err:
        # 让外层（下载分支）可判断失败是否属于证书链错误并自动回退重试
        pass
    with SessionLocal() as db:
        t = db.get(Task, task_id)
        if t is None:
            return None
        if t.status in ("cancelled", "paused"):
            return None
        if run_id and not _is_current_run(task_id, run_id):
            return None  # 旧执行实例退出，不回写任务状态
        if rc == 0:
            transition(t, "completed")
            t.progress = 100
            t.finished_at = dt.datetime.now(dt.timezone.utc)
            _register_files(task_id, "bilibili", produced=list(produced))
            # 以实际产物（可能为 ffmpeg 合并后的 mp4/mp3）校正任务的文件名与大小
            prod = db.scalar(select(FileItem).where(FileItem.task_id == task_id).order_by(FileItem.size.desc()))
            if prod is not None:
                t.file_name = prod.name
                t.total_size = prod.size
                t.downloaded_size = prod.size
            _set_task_files(
                task_id,
                [{"idx": 0, "name": t.file_name or "file", "size": t.total_size, "completed": t.total_size, "selected": True, "status": "completed"}],
                replace=True,
            )
            _notify(task_id, "success", "任务完成", f"{t.title or t.file_name or task_id} 下载完成")
            db.commit()
            return True
        else:
            transition(t, "failed")
            reason = f"yt-dlp 退出码 {rc}"
            if last_err:
                reason = f"{reason}：{last_err[-300:]}"
            else:
                reason = f"{reason}，请查看任务详情或重试"
            t.error = reason
            # 失败任务清理残留产物：yt-dlp 可能已下载完整流文件但后续合并/转码失败，
            # 若保留会在重试时触发 HTTP 416（Range Not Satisfiable）并占用磁盘。
            with _tasks_lock:
                tracked = list((_running.get(task_id) or {}).get("files") or [])
            for p in list(produced) + [q for q in tracked if q not in produced]:
                try:
                    if p.is_file():
                        p.unlink()
                except Exception:
                    pass
            _notify(task_id, "error", "任务失败", t.error or "")
            db.commit()
            return False


def _monitor_aria2(task_id: str, gid: str, run_id: str = "") -> None:
    """轮询 aria2 状态更新进度。磁链元数据完成后自动切换到真实任务 gid。"""
    from .adapters import bt as bt_adapter

    cur_gid = gid
    last_check = 0.0
    while True:
        time.sleep(1.5)
        if run_id and not _is_current_run(task_id, run_id):
            return  # 旧执行实例（已暂停/取消/被新实例接管）立即退出并释放并发名额
        now = time.time()
        if now - last_check < 1.0:
            continue
        last_check = now
        try:
            st = bt_adapter.status(cur_gid)
        except Exception as e:
            if run_id and not _is_current_run(task_id, run_id):
                return
            with SessionLocal() as db:
                t = db.get(Task, task_id)
                if t and t.status == "downloading":
                    transition(t, "failed")
                    t.error = f"aria2 状态查询失败: {e}"
                    db.commit()
                    _notify(task_id, "error", "任务失败", t.error or "")
            return
        # 磁链元数据完成后，aria2 返回 followedBy 指向真实任务 gid
        if st.get("followed_by"):
            real_gid = st["followed_by"][0]
            try:
                bt_adapter.remove(cur_gid)  # 清理元数据占位任务
            except Exception:
                pass
            cur_gid = real_gid
            with SessionLocal() as db:
                t = db.get(Task, task_id)
                if t:
                    opts = dict(t.options or {})
                    opts["aria2_gid"] = real_gid
                    t.options = opts
                    db.commit()
            with _tasks_lock:
                if task_id in _running:
                    _running[task_id]["gid"] = real_gid
            continue
        with SessionLocal() as db:
            t = db.get(Task, task_id)
            if t is None:
                return
            if t.status == "cancelled":
                bt_adapter.remove_download_files(cur_gid)
                return
            if t.status == "paused":
                bt_adapter.pause(cur_gid)
                return
            astat = st["status"]
            if st.get("metadata_pending"):
                # 元数据阶段超时保护：长时间（默认 10 分钟）拿不到元数据则失败，避免无效磁链永久占用并发名额
                with _tasks_lock:
                    h = _running.get(task_id) or {}
                    meta_since = h.get("_meta_since")
                    if not meta_since:
                        h["_meta_since"] = time.time()
                        _running[task_id] = h
                meta_limit = int(get_settings().get("metadata_timeout_sec", 600) or 600)
                if time.time() - ((_running.get(task_id) or {}).get("_meta_since") or time.time()) > meta_limit:
                    try:
                        bt_adapter.remove_download_files(cur_gid)
                    except Exception:
                        pass
                    transition(t, "failed")
                    t.error = f"获取磁链元数据超时（超过 {meta_limit} 秒），请检查磁力链接是否有效或网络是否可用"
                    _notify(task_id, "error", "任务失败", t.error)
                    db.commit()
                    return
                t.title = t.title or "正在获取元数据..."
                t.speed = 0
                t.progress = 0
                db.commit()
                _set_task_files(task_id, [], replace=True)
                continue
            t.total_size = st["total"]
            t.downloaded_size = st["completed"]
            t.progress = st["progress"]
            t.speed = st["speed"]
            if st.get("name"):
                t.title = st["name"]
            # 每文件进度：仅记录已选且非控制/元数据文件
            f_items = []
            for f in st.get("files") or []:
                fpath = str(f.get("path") or "")
                if fpath.endswith(".aria2") or "[METADATA]" in fpath:
                    continue
                f_items.append(
                    {
                        "idx": int(f.get("index") or 0),
                        "name": Path(fpath).name,
                        "size": float(f.get("length") or 0),
                        "completed": float(f.get("completed") or 0),
                        "selected": bool(f.get("selected", True)),
                        "status": ("completed" if astat == "complete" else "") if f.get("selected", True) else "skipped",
                    }
                )
            if f_items:
                _set_task_files(task_id, f_items, replace=True)
            if astat == "complete":
                transition(t, "completed")
                t.progress = 100
                t.finished_at = dt.datetime.now(dt.timezone.utc)
                # 精确登记该任务实际产出的已选文件（避免并发任务/历史文件互相干扰）
                bt_files = [
                    Path(f["path"]).resolve()
                    for f in (st.get("files") or [])
                    if f.get("selected") and f.get("path") and not f["path"].endswith(".aria2") and "[METADATA]" not in f["path"]
                ]
                _register_files(task_id, "bt", produced=bt_files)
                prod = db.scalar(select(FileItem).where(FileItem.task_id == task_id).order_by(FileItem.size.desc()))
                if prod is not None:
                    if prod.name:
                        t.file_name = prod.name
                    t.total_size = prod.size
                    t.downloaded_size = prod.size
                # 标记所有已选文件为完成
                with SessionLocal() as db2:
                    for tf in db2.scalars(select(TaskFile).where(TaskFile.task_id == task_id)).all():
                        if tf.selected:
                            tf.status = "completed"
                            tf.completed = tf.size
                    db2.commit()
                _notify(task_id, "success", "任务完成", f"{t.title or task_id} 下载完成")
                db.commit()
                return
            if astat == "error":
                transition(t, "failed")
                t.error = st.get("error") or "aria2 报告错误"
                _notify(task_id, "error", "任务失败", t.error or "")
                db.commit()
                return
            if astat == "removed":
                # 取消/暂停操作会主动移除 aria2 任务；此时以任务表状态为准，不能标记为失败
                if t.status in ("cancelled", "paused"):
                    db.commit()
                    return
                transition(t, "failed")
                t.error = "任务被 aria2 移除"
                db.commit()
                return
            # active/waiting 均正常
            db.commit()


def _register_files(task_id: str, source_type: str, produced: list[Path] | None = None, indices: list[int] | None = None) -> None:
    """任务完成后登记文件库。
    - produced 指定时只登记这些精确产出的文件（B站 yt-dlp 场景，避免按时间窗误收并发任务的文件）
    - indices 指定时只登记指定文件索引（BT 场景）
    - 否则回退到按时间窗口扫描
    """
    with SessionLocal() as db:
        t = db.get(Task, task_id)
        if not t:
            return
        root = Path(get_settings().get("download_root") or DOWNLOAD_DIR)
        sub = {"bilibili": "bilibili", "bt": "bt", "quark": "quark", "douyin": "douyin", "sph": "sph"}.get(source_type, "other")
        d = root / sub
        if not d.exists():
            return

        def add_file(p: Path) -> bool:
            # 兼容相对路径与绝对路径：
            # yt-dlp 以任务下载子目录 d 为 cwd 运行，其输出可能是相对 d 的路径（如 downloads\bilibili\xxx.mp4）
            # 依次尝试 原路径 / d / root / cwd，任一命中即用其解析后的真实路径
            cand = None
            if p.is_absolute() and p.exists():
                cand = p.resolve()
            else:
                for base in (d, root, Path.cwd()):
                    t2 = base / p
                    if t2.exists():
                        cand = t2.resolve()
                        break
            if cand is None:
                return False
            try:
                rel = cand.relative_to(root.resolve()).as_posix()
            except ValueError:
                return False
            exists = db.scalar(select(FileItem).where(FileItem.rel_path == rel))
            if not exists:
                db.add(
                    FileItem(
                        task_id=task_id,
                        name=cand.name,
                        size=cand.stat().st_size,
                        rel_path=rel,
                        source_type=source_type,
                        created_by=t.created_by,
                    )
                )
            elif exists.task_id != task_id:
                # 同一路径文件被再次下载：复用库记录，归属更新为最近一次产出它的任务，避免任务详情看不到产物
                exists.task_id = task_id
                exists.size = cand.stat().st_size
            return True

        def scan_recent() -> int:
            """回退：目录下比任务创建时间新的文件（仅在精确产物无法命中时使用）。"""
            n = 0
            for p in d.rglob("*"):
                if p.is_file() and not p.name.endswith(".aria2"):
                    try:
                        mtime = dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc)
                    except Exception:
                        continue
                    if t.created_at and mtime >= _as_utc(t.created_at) - dt.timedelta(minutes=1):
                        if add_file(p):
                            n += 1
            return n

        n = 0
        if produced:
            for p in produced:
                if p.is_file() and add_file(p):
                    n += 1
        elif indices:
            # BT：按索引选择对应文件（通过任务记录的目录 + 文件名匹配 aria2 输出）
            for p in d.rglob("*"):
                if p.is_file() and not p.name.endswith(".aria2"):
                    if add_file(p):
                        n += 1
        if n == 0:
            # 精确产物路径不可用（如旧版本编码问题导致的乱码路径）时兜底扫描，避免已完成任务文件库缺失
            scan_recent()
        db.commit()


def _notify(task_id: str, level: str, title: str, content: str) -> None:
    with SessionLocal() as db:
        t = db.get(Task, task_id)
        if not t:
            return
        db.add(Notification(user_id=t.created_by, title=title, content=f"{content}（任务 {t.task_no}）", level=level))
        db.commit()


# ---------- 任务控制操作 ----------
def _run_quark_task(task_id: str, run_id: str, url: str, options: dict, cookie: str | None, root: Path, speed_limit: int) -> None:
    """夸克任务真实执行：下载到 root/quark，更新进度，完成后登记文件库并清理网盘临时转存。

    - 失败：如实转为 failed 并写明原因（含未配置 Cookie / Cookie 失效 / 空间不足 / 接口变化 / 网络等），不伪造成功
    - 暂停/取消：stop_cb 返回 True 即中止，本地 .part 由适配器 finally 清理，网盘临时目录尽力清理
    """
    from .adapters import quark as quark_adapter

    dl_dir = root / "quark"
    dl_dir.mkdir(parents=True, exist_ok=True)
    fids = [str(x) for x in (options.get("file_fids") or []) if x]
    share_title = str(options.get("share_title") or "")
    last = {"t": 0.0}

    def stop_cb() -> bool:
        return bool(run_id) and not _is_current_run(task_id, run_id)

    def track_cb(p: Path) -> None:
        with _tasks_lock:
            h = _running.get(task_id)
            if h is not None:
                h.setdefault("files", []).append(p)

    def temp_cb(fid: str | None, cleared: bool = False) -> None:
        # 持久化网盘临时目录 fid：便于取消/失败兜底清理，以及进程重启后清理遗留；
        # 仅当清理完成且仍是同一个 fid（避免覆盖新跑出来的临时目录）时才移除记录
        with SessionLocal() as db:
            t = db.get(Task, task_id)
            if t is None:
                return
            opts = dict(t.options or {})
            if fid and not cleared:
                opts["quark_temp_fid"] = fid
            elif cleared and fid and opts.get("quark_temp_fid") == fid:
                opts.pop("quark_temp_fid", None)
            t.options = opts
            db.commit()

    def progress_cb(done: float, total: float, speed: float, cur_name: str | None = None) -> None:
        now = time.time()
        # 进度写入节流（约 0.4 秒一次），首尾必写
        if done < total and now - last["t"] < 0.4:
            return
        last["t"] = now
        with SessionLocal() as db:
            t = db.get(Task, task_id)
            if t is None:
                return
            t.downloaded_size = float(done)
            if total and total > 0:
                t.total_size = float(total)
                t.progress = round(min(100.0, done * 100.0 / total), 1)
            t.speed = float(speed or 0)
            if cur_name:
                t.file_name = sanitize_filename(str(cur_name))
            db.commit()
        if cur_name:
            # 按当前文件名更新每文件进度：已完成前置文件置 completed，当前文件 downloading
            _update_quark_file_progress(task_id, str(cur_name), float(done or 0), float(speed or 0))

    def plan_cb(chosen: list[dict]) -> None:
        # 文件清单确认后写入每文件进度（初始 pending）
        _set_task_files(
            task_id,
            [
                {"idx": i, "name": str(f.get("name") or f"文件 {i + 1}"), "size": float(f.get("size") or 0), "completed": 0.0, "selected": True, "status": "pending"}
                for i, f in enumerate(chosen)
            ],
            replace=True,
        )

    produced: list[Path] = []
    try:
        produced = quark_adapter.download_share(
            url,
            fids,
            cookie,
            dl_dir,
            progress_cb=progress_cb,
            stop_cb=stop_cb,
            speed_limit_kbps=speed_limit,
            track_cb=track_cb,
            temp_dir_cb=temp_cb,
            share_title=share_title,
            plan_cb=plan_cb,
        )
    except quark_adapter.QuarkAdapterError as e:
        if e.code == "cancelled" or stop_cb():
            return  # 暂停/取消：状态由操作接口写入，旧执行实例不再回写
        msg = f"[{e.code}] {e.message}"
        with SessionLocal() as db:
            t = db.get(Task, task_id)
            if t is not None and t.status in ("downloading", "queued"):
                try:
                    transition(t, "failed")
                except TaskError:
                    t.status = "failed"
                t.error = msg[:2000]
                t.speed = 0
                db.commit()
        _notify(task_id, "error", "夸克任务下载失败", msg[:200])
        return
    except Exception as e:
        if stop_cb():
            return
        msg = f"夸克任务执行异常：{str(e)[:300]}"
        with SessionLocal() as db:
            t = db.get(Task, task_id)
            if t is not None and t.status in ("downloading", "queued"):
                try:
                    transition(t, "failed")
                except TaskError:
                    t.status = "failed"
                t.error = msg[:2000]
                t.speed = 0
                db.commit()
        _notify(task_id, "error", "夸克任务下载失败", msg[:200])
        return

    # 成功：如果期间被暂停/取消/重试，则不再写回（旧执行实例）
    if run_id and not _is_current_run(task_id, run_id):
        return
    with SessionLocal() as db:
        t = db.get(Task, task_id)
        if t is None:
            return
        if t.status in ("cancelled", "paused"):
            return
        try:
            transition(t, "completed")
        except TaskError:
            return
        t.progress = 100
        t.speed = 0
        t.finished_at = dt.datetime.now(dt.timezone.utc)
        _register_files(task_id, "quark", produced=list(produced))
        prod_files = db.scalars(select(FileItem).where(FileItem.task_id == task_id)).all()
        total_sz = sum(int(f.size or 0) for f in prod_files)
        if total_sz:
            t.total_size = float(total_sz)
            t.downloaded_size = float(total_sz)
        if len(produced) == 1:
            t.file_name = produced[0].name
        elif prod_files:
            t.file_name = prod_files[0].name
        db.commit()
        # 标记全部文件为完成
        with SessionLocal() as db2:
            rows = db2.scalars(select(TaskFile).where(TaskFile.task_id == task_id).order_by(TaskFile.idx)).all()
            if rows:
                for tf in rows:
                    tf.status = "completed"
                    tf.completed = tf.size
            else:
                for i, pf in enumerate(prod_files or []):
                    db2.add(TaskFile(task_id=task_id, idx=i, name=pf.name, size=float(pf.size or 0), completed=float(pf.size or 0), selected=True, status="completed"))
            db2.commit()
        _notify(task_id, "success", "任务完成", f"{t.title or t.file_name or task_id} 下载完成（{len(produced)} 个文件）")


def _update_quark_file_progress(task_id: str, cur_name: str, done_total: float, speed: float) -> None:
    """按夸克进度回调更新每文件进度（跨文件累计 done_total：用各文件 size 推导当前文件已完成字节）。"""
    try:
        with SessionLocal() as db:
            rows = db.scalars(select(TaskFile).where(TaskFile.task_id == task_id).order_by(TaskFile.idx)).all()
            if not rows:
                return
            cname = sanitize_filename(str(cur_name or ""))
            cum = 0.0
            cur_idx = None
            for r in rows:
                if cname and r.name == cname:
                    cur_idx = r.idx
                    break
                cum += float(r.size or 0)
            if cur_idx is None:
                # 名字不完全匹配（如重名自动加序号）：按累计字节定位当前文件
                cum = 0.0
                for r in rows:
                    sz = float(r.size or 0)
                    if done_total < cum + sz or sz <= 0:
                        cur_idx = r.idx
                        break
                    cum += sz
            for r in rows:
                sz = float(r.size or 0)
                if r.idx < (cur_idx if cur_idx is not None else 10**9):
                    r.status = "completed"
                    if sz > 0:
                        r.completed = sz
                elif r.idx == cur_idx:
                    if r.idx == 0:
                        r.completed = min(done_total, sz) if sz > 0 else done_total
                    else:
                        base = sum(float(x.size or 0) for x in rows if x.idx < r.idx)
                        r.completed = min(max(0.0, done_total - base), sz) if sz > 0 else max(0.0, done_total - base)
                    if sz > 0 and r.completed >= sz:
                        r.status = "completed"
                    else:
                        r.status = "downloading"
                else:
                    if r.status not in ("completed",):
                        r.status = "pending"
            db.commit()
    except Exception:
        pass


def _run_douyin_task(task_id: str, run_id: str, url: str, options: dict, cookie: str | None, root: Path, speed_limit: int) -> None:
    """抖音任务真实执行：下载到 root/douyin，更新进度，完成后登记文件库。

    - 视频：按 options["quality_id"]（ratio 档位，如 1080p）下载无水印 MP4；标题_档位.mp4
    - 图集：逐张下载无水印原图（标题_01.jpg ...），进度按张数百分比
    - 失败：如实转为 failed 并写明原因（含风控 blocked / 失效 expired / 网络等），不伪造成功
    - 暂停/取消：stop_cb 返回 True 即中止，本地 .part 由适配器清理，tracked 文件由 cancel_task 清理
    """
    from .adapters import douyin as douyin_adapter

    dl_dir = root / "douyin"
    dl_dir.mkdir(parents=True, exist_ok=True)
    state = {"is_note": False, "last_t": 0.0, "last_done": 0.0, "speed": 0.0}

    def stop_cb() -> bool:
        return bool(run_id) and not _is_current_run(task_id, run_id)

    def track_cb(p: Path) -> None:
        with _tasks_lock:
            h = _running.get(task_id)
            if h is not None:
                h.setdefault("files", []).append(p)
        try:
            with SessionLocal() as db:
                t = db.get(Task, task_id)
                if t is not None and t.file_name != p.name:
                    t.file_name = p.name
                    db.commit()
        except Exception:
            pass

    def meta_cb(meta: dict) -> None:
        state["is_note"] = bool(meta.get("is_note"))
        with SessionLocal() as db:
            t = db.get(Task, task_id)
            if t is None:
                return
            opts = dict(t.options or {})
            changed = False
            if meta.get("aweme_id") and opts.get("aweme_id") != meta.get("aweme_id"):
                opts["aweme_id"] = meta.get("aweme_id")
                changed = True
            if meta.get("is_note") is not None and opts.get("is_note") != bool(meta.get("is_note")):
                opts["is_note"] = bool(meta.get("is_note"))
                changed = True
            if meta.get("image_count"):
                if opts.get("image_count") != meta.get("image_count"):
                    opts["image_count"] = meta.get("image_count")
                    changed = True
            # 图集：初始化每文件进度清单（待下载）
            if meta.get("is_note"):
                imgs = list(meta.get("images") or [])
                if imgs and not opts.get("_dy_files_init"):
                    opts["_dy_files_init"] = True
                    changed = True
                    db.commit()
                    _set_task_files(
                        task_id,
                        [{"idx": i, "name": f"图片 {i + 1}", "size": 0, "completed": 0, "selected": True, "status": "pending"} for i in range(len(imgs))],
                        replace=True,
                    )
            else:
                # 视频：若任务总大小未知，用所选档位大小预填（便于进度百分比与磁盘空间展示）
                qs = meta.get("qualities") or []
                wanted = str(opts.get("quality_id") or "").strip()
                q = next((x for x in qs if str(x.get("id")) == wanted), None) if wanted else None
                if q is None:
                    q = next((x for x in qs if x.get("best")), qs[0] if qs else None)
                if q and q.get("size") and not t.total_size:
                    t.total_size = float(q.get("size"))
                    changed = True
                if q and opts.get("quality_id") in (None, "") and q.get("id"):
                    opts["quality_id"] = q.get("id")
                    opts["quality_label"] = q.get("label")
                    changed = True
            if changed:
                t.options = opts
                db.commit()

    def progress_cb(done: float, total: float, speed: float, cur_name: str | None = None) -> None:
        now = time.time()
        if state["is_note"]:
            # 图集：done/total 为「图片张数」，进度按百分比；无字节总量
            if done < total and now - state["last_t"] < 0.4:
                return
            state["last_t"] = now
            with SessionLocal() as db:
                t = db.get(Task, task_id)
                if t is None:
                    return
                if total and total > 0:
                    t.progress = round(min(100.0, done * 100.0 / total), 1)
                if cur_name:
                    t.file_name = sanitize_filename(str(cur_name))
                db.commit()
            return
        # 视频：done/total 为字节，按字节差估算速度
        dt_s = now - state["last_t"]
        if done < (total or 0) and dt_s < 0.4:
            return
        spd = float(speed or 0)
        if spd <= 0 and dt_s > 0:
            spd = max(0.0, (done - state["last_done"]) / dt_s)
        state["last_t"] = now
        state["last_done"] = done
        state["speed"] = spd
        with SessionLocal() as db:
            t = db.get(Task, task_id)
            if t is None:
                return
            t.downloaded_size = float(done)
            if total and total > 0:
                t.total_size = float(total)
                t.progress = round(min(100.0, done * 100.0 / total), 1)
            t.speed = spd
            if cur_name:
                t.file_name = sanitize_filename(str(cur_name))
            db.commit()

    produced: list[Path] = []
    try:
        produced = douyin_adapter.download_share(
            url,
            options=options,
            dl_dir=dl_dir,
            cookie=cookie,
            progress_cb=progress_cb,
            stop_cb=stop_cb,
            speed_limit_kbps=speed_limit,
            track_cb=track_cb,
            meta_cb=meta_cb,
        )
    except douyin_adapter.DouyinAdapterError as e:
        if e.code == "cancelled" or stop_cb():
            return  # 暂停/取消：状态由操作接口写入，旧执行实例不再回写
        msg = f"[{e.code}] {e.message}"
        with SessionLocal() as db:
            t = db.get(Task, task_id)
            if t is not None and t.status in ("downloading", "queued"):
                try:
                    transition(t, "failed")
                except TaskError:
                    t.status = "failed"
                t.error = msg[:2000]
                t.speed = 0
                db.commit()
        _notify(task_id, "error", "抖音任务下载失败", msg[:200])
        return
    except Exception as e:
        if stop_cb():
            return
        msg = f"抖音任务执行异常：{str(e)[:300]}"
        with SessionLocal() as db:
            t = db.get(Task, task_id)
            if t is not None and t.status in ("downloading", "queued"):
                try:
                    transition(t, "failed")
                except TaskError:
                    t.status = "failed"
                t.error = msg[:2000]
                t.speed = 0
                db.commit()
        _notify(task_id, "error", "抖音任务下载失败", msg[:200])
        return

    # 成功：如果期间被暂停/取消/重试，则不再写回（旧执行实例）
    if run_id and not _is_current_run(task_id, run_id):
        return
    with SessionLocal() as db:
        t = db.get(Task, task_id)
        if t is None:
            return
        if t.status in ("cancelled", "paused"):
            return
        try:
            transition(t, "completed")
        except TaskError:
            return
        t.progress = 100
        t.speed = 0
        t.finished_at = dt.datetime.now(dt.timezone.utc)
        _register_files(task_id, "douyin", produced=list(produced))
        prod_files = db.scalars(select(FileItem).where(FileItem.task_id == task_id)).all()
        total_sz = sum(int(f.size or 0) for f in prod_files)
        if total_sz:
            t.total_size = float(total_sz)
            t.downloaded_size = float(total_sz)
        if len(produced) == 1:
            t.file_name = produced[0].name
        elif prod_files:
            t.file_name = prod_files[0].name
        db.commit()
        # 标记全部文件为完成
        with SessionLocal() as db2:
            rows = db2.scalars(select(TaskFile).where(TaskFile.task_id == task_id).order_by(TaskFile.idx)).all()
            if rows:
                for tf in rows:
                    tf.status = "completed"
                    tf.completed = tf.size
            else:
                for i, pf in enumerate(prod_files or []):
                    db2.add(TaskFile(task_id=task_id, idx=i, name=pf.name, size=float(pf.size or 0), completed=float(pf.size or 0), selected=True, status="completed"))
            db2.commit()
        _notify(task_id, "success", "任务完成", f"{t.title or t.file_name or task_id} 下载完成（{len(produced)} 个文件）")


def _run_sph_task(task_id: str, run_id: str, url: str, options: dict, cookie: str | None, root: Path, speed_limit: int) -> None:
    """视频号任务真实执行：下载开始时重新解析拿最新直链 → Chrome UA + Referer 流式下载到 root/sph。

    - 直链有时效：适配器在下载开始重新解析元宝 + 视频号接口，不把首次预览直链当长期地址
    - 清晰度：按 options["quality_id"]（h264 优先，其次 default、h265）；文件名 标题[_h264|_h265].mp4
    - 失败：如实转为 failed 并写明原因（缺凭证 / 过期 / 接口变动 / 网络等），不伪造成功
    - 暂停/取消：stop_cb 返回 True 即中止，本地 .part 由适配器清理，tracked 文件由 cancel_task 清理
    """
    from .adapters import sph as sph_adapter

    dl_dir = root / "sph"
    dl_dir.mkdir(parents=True, exist_ok=True)
    state = {"last_t": 0.0, "last_done": 0.0}

    def stop_cb() -> bool:
        return bool(run_id) and not _is_current_run(task_id, run_id)

    def track_cb(p: Path) -> None:
        with _tasks_lock:
            h = _running.get(task_id)
            if h is not None:
                h.setdefault("files", []).append(p)
        try:
            with SessionLocal() as db:
                t = db.get(Task, task_id)
                if t is not None and t.file_name != p.name:
                    t.file_name = p.name
                    db.commit()
        except Exception:
            pass

    def meta_cb(meta: dict) -> None:
        with SessionLocal() as db:
            t = db.get(Task, task_id)
            if t is None:
                return
            opts = dict(t.options or {})
            changed = False
            if meta.get("export_id") and opts.get("export_id") != meta.get("export_id"):
                opts["export_id"] = meta.get("export_id")
                changed = True
            qs = meta.get("qualities") or []
            wanted = str(opts.get("quality_id") or "").strip()
            q = next((x for x in qs if str(x.get("id")) == wanted), None) if wanted else None
            if q is None:
                q = next((x for x in qs if x.get("best")), qs[0] if qs else None)
            if q and q.get("size") and not t.total_size:
                t.total_size = float(q.get("size"))
                changed = True
            if q and not opts.get("quality_id") and q.get("id"):
                opts["quality_id"] = q.get("id")
                opts["quality_label"] = q.get("label")
                changed = True
            if changed:
                t.options = opts
                db.commit()

    def progress_cb(done: float, total: float, speed: float, cur_name: str | None = None) -> None:
        now = time.time()
        dt_s = now - state["last_t"]
        if done < (total or 0) and dt_s < 0.35:
            return
        spd = float(speed or 0)
        if spd <= 0 and dt_s > 0:
            spd = max(0.0, (done - state["last_done"]) / dt_s)
        state["last_t"] = now
        state["last_done"] = done
        with SessionLocal() as db:
            t = db.get(Task, task_id)
            if t is None:
                return
            t.downloaded_size = float(done)
            if total and total > 0:
                t.total_size = float(total)
                t.progress = round(min(100.0, done * 100.0 / total), 1)
            t.speed = spd
            if cur_name:
                t.file_name = sanitize_filename(str(cur_name))
            db.commit()

    produced: list[Path] = []
    try:
        produced = sph_adapter.download_share(
            url,
            options=options,
            dl_dir=dl_dir,
            cookie=cookie,
            progress_cb=progress_cb,
            stop_cb=stop_cb,
            speed_limit_kbps=speed_limit,
            track_cb=track_cb,
            meta_cb=meta_cb,
        )
    except sph_adapter.SphAdapterError as e:
        if e.code == "cancelled" or stop_cb():
            return  # 暂停/取消：状态由操作接口写入，旧执行实例不再回写
        msg = f"[{e.code}] {e.message}"
        with SessionLocal() as db:
            t = db.get(Task, task_id)
            if t is not None and t.status in ("downloading", "queued"):
                try:
                    transition(t, "failed")
                except TaskError:
                    t.status = "failed"
                t.error = msg[:2000]
                t.speed = 0
                db.commit()
        _notify(task_id, "error", "视频号任务下载失败", msg[:200])
        return
    except Exception as e:
        if stop_cb():
            return
        msg = f"视频号任务执行异常：{str(e)[:300]}"
        with SessionLocal() as db:
            t = db.get(Task, task_id)
            if t is not None and t.status in ("downloading", "queued"):
                try:
                    transition(t, "failed")
                except TaskError:
                    t.status = "failed"
                t.error = msg[:2000]
                t.speed = 0
                db.commit()
        _notify(task_id, "error", "视频号任务下载失败", msg[:200])
        return

    # 成功：如果期间被暂停/取消/重试，则不再写回（旧执行实例）
    if run_id and not _is_current_run(task_id, run_id):
        return
    with SessionLocal() as db:
        t = db.get(Task, task_id)
        if t is None:
            return
        if t.status in ("cancelled", "paused"):
            return
        try:
            transition(t, "completed")
        except TaskError:
            return
        t.progress = 100
        t.speed = 0
        t.finished_at = dt.datetime.now(dt.timezone.utc)
        _register_files(task_id, "sph", produced=list(produced))
        prod_files = db.scalars(select(FileItem).where(FileItem.task_id == task_id)).all()
        total_sz = sum(int(f.size or 0) for f in prod_files)
        if total_sz:
            t.total_size = float(total_sz)
            t.downloaded_size = float(total_sz)
        if len(produced) == 1:
            t.file_name = produced[0].name
        elif prod_files:
            t.file_name = prod_files[0].name
        db.commit()
        # 标记全部文件为完成
        with SessionLocal() as db2:
            rows = db2.scalars(select(TaskFile).where(TaskFile.task_id == task_id).order_by(TaskFile.idx)).all()
            if rows:
                for tf in rows:
                    tf.status = "completed"
                    tf.completed = tf.size
            else:
                for i, pf in enumerate(prod_files or []):
                    db2.add(TaskFile(task_id=task_id, idx=i, name=pf.name, size=float(pf.size or 0), completed=float(pf.size or 0), selected=True, status="completed"))
            db2.commit()
        _notify(task_id, "success", "任务完成", f"{t.title or t.file_name or task_id} 下载完成（{len(produced)} 个文件）")


def _stop_runtime_handle(task_id: str, pause_aria2: bool = False) -> list[str]:
    """立即作用于运行中的进程/aria2 任务（不必等下一次输出行）。返回清理的文件列表。"""
    from .adapters import bt as bt_adapter

    removed: list[str] = []
    with _tasks_lock:
        h = _running.get(task_id) or {}
        proc = h.get("proc")
        gid = h.get("gid")
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        except Exception:
            pass
    if gid:
        try:
            if pause_aria2:
                bt_adapter.pause(gid)
            else:
                removed = bt_adapter.remove_download_files(gid)
        except Exception:
            pass
    return removed


def _invalidate_run(task_id: str) -> None:
    """使任务当前执行实例立即失效并释放并发名额（暂停/取消后由调度器重新拉起新实例）。"""
    with _tasks_lock:
        h = _running.get(task_id)
        if h is not None:
            h["alive"] = False
            h["run_id"] = None


def pause_task(task_id: str) -> None:
    """下载中 -> 已暂停（杀进程/暂停 gid，下次继续重新排队）。"""
    with SessionLocal() as db:
        t = db.get(Task, task_id)
        if not t or t.status != "downloading":
            raise TaskError(f"当前状态 {t.status if t else 'N/A'} 不允许暂停")
        transition(t, "paused")
        t.speed = 0
        db.commit()
    _stop_runtime_handle(task_id, pause_aria2=True)
    _invalidate_run(task_id)  # 旧监控线程立即退出，不留占并发名额


def resume_task(task_id: str) -> None:
    """已暂停 -> 排队（由调度器重新拉起）。"""
    with SessionLocal() as db:
        t = db.get(Task, task_id)
        if not t or t.status != "paused":
            raise TaskError(f"当前状态 {t.status if t else 'N/A'} 不允许继续")
        transition(t, "queued")
        db.commit()


def cancel_task(task_id: str) -> list[str]:
    """取消任务并清理未完成临时文件。"""
    from .adapters import bt as bt_adapter

    removed: list[str] = []
    # 先取出运行句柄中记录的、本任务由 yt-dlp / 夸克适配器实际创建的目标文件（取消杀进程后句柄仍保留，供精确清理）
    with _tasks_lock:
        tracked_files = list((_running.get(task_id) or {}).get("files") or [])
    with SessionLocal() as db:
        t = db.get(Task, task_id)
        if not t or t.status in ("completed", "cancelled"):
            raise TaskError("任务已完成或已取消")
        old_gid = (t.options or {}).get("aria2_gid")
        src_type_early = t.source_type
        if t.status not in ("cancelled",):
            if "cancelled" in ALLOWED_TRANSITIONS.get(t.status, []):
                transition(t, "cancelled")
            else:
                t.status = "cancelled"
        t.speed = 0
        db.commit()
    # 使旧执行实例失效并释放并发名额（须在清理文件前完成：旧线程不得再回写状态或占用名额）
    _invalidate_run(task_id)
    # 立即停止运行中的进程/gid 并清理（返回清理的文件列表）
    removed = _stop_runtime_handle(task_id, pause_aria2=False)
    if src_type_early in ("quark", "douyin", "sph"):
        # 夸克/抖音/视频号任务：线程可能在「转存/取直链/解析」阶段（无进度输出），不会立刻响应失效；
        # 这里轮询等待当前 run 结束（最多约 35 秒，覆盖一次转存轮询与直链/解析请求的超时），
        # 确保适配器 finally 已清理本地 .part 与临时状态；超时则继续下面的兜底清理。
        deadline = time.time() + 35
        while time.time() < deadline:
            with _tasks_lock:
                h = _running.get(task_id) or {}
                if not h.get("alive"):
                    break
            time.sleep(0.2)
    if old_gid:
        # 兜底：若运行句柄中没有 gid（如重启后接管），按持久化 gid 再清一次
        try:
            extra = bt_adapter.remove_download_files(old_gid)
            for f in extra:
                if f not in removed:
                    removed.append(f)
        except Exception:
            pass
    # 清理未完成临时文件（取消时进程被杀，清理 .part/.ytdl/.aria2 控制文件与未完成数据）
    try:
        root = Path(get_settings().get("download_root") or DOWNLOAD_DIR)
        with SessionLocal() as db:
            t = db.get(Task, task_id)
            if not t:
                return removed
            source_type = t.source_type
            cutoff = t.created_at
            task_btih = ((t.options or {}).get("btih") or "").lower()
        if source_type == "bt":
            bt_dir = root / "bt"
            # 1) 清理 .aria2 控制文件及其对应的未完成文件（aria2 的 .aria2 文件与数据文件同名；含多层目录同名的顶层控制文件）
            if bt_dir.exists():
                for ctrl in list(bt_dir.rglob("*.aria2")):
                    # 候选数据文件：去掉 .aria2 后缀（顶层控制文件 Big Buck Bunny.aria2 对应目录 Big Buck Bunny/）
                    data_file = ctrl.with_suffix("")
                    for p in (ctrl, data_file):
                        if p.exists() and p.is_file():
                            try:
                                mtime = dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc)
                            except Exception:
                                mtime = None
                            if cutoff and mtime and mtime >= _as_utc(cutoff) - dt.timedelta(seconds=1):
                                p.unlink()
                                removed.append(str(p))
                # 2) 清理该任务目录中最近创建的空目录
                for d in sorted([p for p in bt_dir.iterdir() if p.is_dir()], reverse=True):
                    try:
                        if not any(d.iterdir()) and cutoff and dt.datetime.fromtimestamp(d.stat().st_mtime, dt.timezone.utc) >= _as_utc(cutoff) - dt.timedelta(seconds=1):
                            d.rmdir()
                            removed.append(str(d))
                    except Exception:
                        pass
                # 3) 清理该任务的 .torrent 残留副本
                for tf in list(bt_dir.glob("*.torrent")):
                    try:
                        if cutoff and dt.datetime.fromtimestamp(tf.stat().st_mtime, dt.timezone.utc) >= _as_utc(cutoff) - dt.timedelta(seconds=1):
                            tf.unlink()
                            removed.append(str(tf))
                    except Exception:
                        pass
        elif source_type == "bilibili":
            d = (root / "bilibili").resolve()

            def _clean_one(p: Path) -> None:
                """清理单个 yt-dlp 产物及其未完成控制文件（仅限 bilibili 下载目录内）。"""
                try:
                    rp = p.resolve()
                except Exception:
                    return
                if d not in rp.parents:
                    return
                for cand in (rp, Path(str(rp) + ".part"), Path(str(rp) + ".ytdl"), Path(str(rp) + ".temp")):
                    try:
                        if cand.exists() and cand.is_file():
                            cand.unlink()
                            removed.append(str(cand))
                    except Exception:
                        pass

            # 1) 主路径：精确清理 yt-dlp 输出过的目标文件（含分片流文件、.part）
            for p in tracked_files:
                _clean_one(p if p.is_absolute() else (d / p))
            # 2) 兜底（如重启后句柄丢失）：仅清理该任务创建时间之后产生的临时/分片文件
            if not tracked_files and d.exists():
                for p in d.rglob("*"):
                    if not p.is_file():
                        continue
                    try:
                        mtime = dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc)
                    except Exception:
                        continue
                    if not (cutoff and mtime >= _as_utc(cutoff)):
                        continue
                    name = p.name
                    is_tmp = p.suffix in (".part", ".ytdl", ".temp")
                    is_stream = bool(re.search(r"\.f\d+\.(mp4|m4a|webm|flv|mkv)$", name))
                    if is_tmp or is_stream:
                        _clean_one(p)
            # 3) 清理本任务产生的空 YouTube 临时目录等遗留空目录
            try:
                if d.exists():
                    for sub in sorted([p for p in d.iterdir() if p.is_dir()], reverse=True):
                        if not any(sub.iterdir()):
                            sub.rmdir()
            except Exception:
                pass
        elif source_type == "douyin":
            # 抖音：清理本地未完成/已下载文件（精确 tracked 优先，兜底清理任务创建后产生的 .part / 文件）
            d = (root / "douyin").resolve()

            def _clean_douyin_one(p: Path) -> None:
                try:
                    rp = p.resolve()
                except Exception:
                    return
                if rp != d and d not in rp.parents:
                    return
                for cand in (rp, Path(str(rp) + ".part"), Path(str(rp) + ".temp")):
                    try:
                        if cand.exists() and cand.is_file():
                            cand.unlink()
                            removed.append(str(cand))
                    except Exception:
                        pass

            for p in tracked_files:
                _clean_douyin_one(p if p.is_absolute() else (d / p))
            if d.exists():
                for p in d.rglob("*.part"):
                    try:
                        mtime = dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc)
                    except Exception:
                        continue
                    if cutoff and mtime >= _as_utc(cutoff):
                        _clean_douyin_one(p)
                # tracked 为空时（如重启后句柄丢失）：清理任务创建后修改过的普通文件（保守：仅本次任务时间窗内的）
                if not tracked_files:
                    for p in d.rglob("*"):
                        if p.is_file():
                            try:
                                mtime = dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc)
                            except Exception:
                                continue
                            if cutoff and mtime >= _as_utc(cutoff):
                                _clean_douyin_one(p)
        elif source_type == "sph":
            # 视频号：清理本地未完成/已下载文件（精确 tracked 优先，兜底清理任务创建后产生的 .part / 文件）
            d = (root / "sph").resolve()

            def _clean_sph_one(p: Path) -> None:
                try:
                    rp = p.resolve()
                except Exception:
                    return
                if rp != d and d not in rp.parents:
                    return
                for cand in (rp, Path(str(rp) + ".part"), Path(str(rp) + ".temp")):
                    try:
                        if cand.exists() and cand.is_file():
                            cand.unlink()
                            removed.append(str(cand))
                    except Exception:
                        pass

            for p in tracked_files:
                _clean_sph_one(p if p.is_absolute() else (d / p))
            if d.exists():
                for p in d.rglob("*.part"):
                    try:
                        mtime = dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc)
                    except Exception:
                        continue
                    if cutoff and mtime >= _as_utc(cutoff):
                        _clean_sph_one(p)
                # tracked 为空时（如重启后句柄丢失）：清理任务创建后修改过的普通文件（保守：仅本次任务时间窗内的）
                if not tracked_files:
                    for p in d.rglob("*"):
                        if p.is_file():
                            try:
                                mtime = dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc)
                            except Exception:
                                continue
                            if cutoff and mtime >= _as_utc(cutoff):
                                _clean_sph_one(p)
        elif source_type == "quark":
            # 1) 清理本地未完成/已下载文件（精确 tracked 优先，兜底清理任务创建后产生的 .part）
            d = (root / "quark").resolve()

            def _clean_quark_one(p: Path) -> None:
                try:
                    rp = p.resolve()
                except Exception:
                    return
                if rp != d and d not in rp.parents:
                    return
                for cand in (rp, Path(str(rp) + ".part")):
                    try:
                        if cand.exists() and cand.is_file():
                            cand.unlink()
                            removed.append(str(cand))
                    except Exception:
                        pass

            for p in tracked_files:
                _clean_quark_one(p if p.is_absolute() else (d / p))
            if d.exists():
                for p in d.rglob("*.part"):
                    try:
                        mtime = dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc)
                    except Exception:
                        continue
                    if cutoff and mtime >= _as_utc(cutoff):
                        _clean_quark_one(p)
                # tracked 为空时（如重启后句柄丢失）：清理任务创建后修改过的普通文件（保守：仅本次任务时间窗内的）
                if not tracked_files:
                    for p in d.rglob("*"):
                        if p.is_file():
                            try:
                                mtime = dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc)
                            except Exception:
                                continue
                            if cutoff and mtime >= _as_utc(cutoff):
                                _clean_quark_one(p)
            # 2) 尽力清理网盘临时转存目录（依据任务持久化的 quark_temp_fid）
            q_temp_fid = (t.options or {}).get("quark_temp_fid") if t else None
            if q_temp_fid:
                try:
                    from .cookie_store import resolve_cookie_for_user_id

                    q_cookie = resolve_cookie_for_user_id("quark", t.created_by if t else None, factory=SessionLocal)
                    from .adapters import quark as quark_adapter

                    if quark_adapter.cleanup_temp_dir_by_fid(q_cookie, q_temp_fid):
                        with SessionLocal() as db3:
                            t3 = db3.get(Task, task_id)
                            if t3 is not None:
                                opts3 = dict(t3.options or {})
                                opts3.pop("quark_temp_fid", None)
                                t3.options = opts3
                                db3.commit()
                except Exception:
                    pass
    except Exception:
        pass
    return removed


def retry_task(task_id: str) -> None:
    """失败 -> 排队（重新执行）。"""
    with SessionLocal() as db:
        t = db.get(Task, task_id)
        if not t or t.status != "failed":
            raise TaskError(f"当前状态 {t.status if t else 'N/A'} 不允许重试")
        transition(t, "queued")
        t.error = None
        t.progress = 0
        t.downloaded_size = 0
        db.commit()


# ---------- 重启恢复 ----------
def recover_on_startup() -> int:
    """程序重启恢复：下载中的任务重置为排队（aria2 由其会话文件自恢复）。"""
    n = 0
    with SessionLocal() as db:
        rows = db.scalars(select(Task).where(Task.status.in_(["downloading", "parsing"]))).all()
        for t in rows:
            t.status = "queued"
            t.speed = 0
            t.error = None
            n += 1
        db.commit()
    return n


def _self_heal_bilibili_files() -> int:
    """启动自愈：已完成但文件库无记录的 B 站/抖音/视频号任务（历史编码问题或异常中断遗留），按标题匹配下载目录实际产物补登记。"""
    with SessionLocal() as db:
        root = Path(get_settings().get("download_root") or DOWNLOAD_DIR)
        fixed = 0
        for stype, sub in (("bilibili", "bilibili"), ("douyin", "douyin"), ("sph", "sph")):
            d = root / sub
            if not d.exists():
                continue
            rows = db.scalars(select(Task).where(Task.source_type == stype, Task.status == "completed")).all()
            try:
                files = sorted([p.resolve() for p in d.iterdir() if p.is_file()], key=lambda p: p.name)
            except Exception:
                continue
            for t in rows:
                has = db.scalar(select(FileItem).where(FileItem.task_id == t.id))
                if has is not None:
                    continue
                title = sanitize_filename((t.title or "").strip())
                if not title:
                    continue
                cands = []
                for p in files:
                    if p.suffix.lower() not in (".mp4", ".mkv", ".webm", ".flv", ".mp3", ".m4a", ".jpg", ".jpeg", ".png", ".webp"):
                        continue
                    # 单文件（视频）：标题.mp4 或 标题_1080p.mp4；图集：标题_01.jpg ...；图集任务标题可能被截断
                    if p.name.startswith(title[:80]) or (title[:30] and p.name.startswith(title[:30])):
                        cands.append(p)
                if not cands:
                    continue
                for cand in cands:
                    rel = cand.relative_to(root.resolve()).as_posix()
                    exists = db.scalar(select(FileItem).where(FileItem.rel_path == rel))
                    if exists is None:
                        db.add(FileItem(task_id=t.id, name=cand.name, size=cand.stat().st_size, rel_path=rel, source_type=stype, created_by=t.created_by))
                    else:
                        exists.task_id = t.id
                        exists.size = cand.stat().st_size
                t.file_name = cands[0].name
                t.total_size = sum(p.stat().st_size for p in cands)
                t.downloaded_size = t.total_size
                fixed += 1
        if fixed:
            db.commit()
        return fixed


# ---------- 保留天数：清理过期终态任务 / 过期文件 / 遗留临时目录与 .part（后台自动执行 + 手动触发） ----------
PURGE_INTERVAL_SEC = int(__import__("os").environ.get("LINKHUB_AUTO_PURGE_SEC", "3600"))  # 后台自动清理巡检间隔（秒，最小 10）
AUTO_PURGE_GRACE_SEC = int(__import__("os").environ.get("LINKHUB_AUTO_PURGE_GRACE_SEC", "8"))  # 启动后延迟（测试可设为 0）
_last_purge_window: dict = {"bucket": -1, "ts": 0.0}


def _purge_bucket(now: float | None = None) -> int:
    return int((time.time() if now is None else now) // max(1, PURGE_INTERVAL_SEC))


def auto_purge_tick(*, force_window: bool = False) -> dict | None:
    """后台自动清理巡检（由调度循环每 2 秒调用）：按 retention_days 周期执行。

    - 每个周期（PURGE_INTERVAL_SEC，默认 3600 秒）内最多执行一次（跨周期判定基于时间桶，避免启动/重启重复执行）；
    - 恰好与上一周期同一桶（重启后立即落入同一窗口）则跳过，force_window=True 时忽略该保护；
    - 仅在确有清理动作时写操作日志/通知管理员，异常不中断调度。
    """
    now = time.time()
    bucket = _purge_bucket(now)
    if not force_window and _last_purge_window.get("bucket") == bucket:
        return None
    _last_purge_window["bucket"] = bucket
    _last_purge_window["ts"] = now
    try:
        res = purge_expired_tasks()
    except Exception as e:  # 清理异常不能中断调度循环
        print(f"[scheduler] auto purge error: {e}", flush=True)
        return None
    if res is None:
        return None
    did = any(
        int(res.get(k) or 0) > 0
        for k in ("removed_tasks", "removed_files", "cleaned_temp_dirs", "removed_part_files", "removed_metadata_torrents", "removed_parse_records")
    )
    if did:
        detail = (
            f"自动清理（保留 {res['days']} 天）：清理过期任务 {res['removed_tasks']} 条、"
            f"过期文件 {res['removed_files']} 个（磁盘 {res['removed_disk_files']} 个）、"
            f"夸克遗留临时目录 {res['cleaned_temp_dirs']} 个、遗留 .part {res['removed_part_files']} 个"
        )
        try:
            from .services import write_op_log

            write_op_log(module="task", action="auto_purge_expired", obj="system", detail=detail)
            with SessionLocal() as db:
                from .models import Role as _Role

                role = db.scalar(select(_Role).where(_Role.code == "super_admin"))
                if role:
                    admins = db.scalars(select(User).where(User.role_id == role.id, User.is_active == True)).all()  # noqa: E712
                    for a in admins:
                        db.add(Notification(user_id=a.id, title="自动清理完成", content=detail, level="info"))
                    db.commit()
        except Exception:
            pass
        print(f"[scheduler] {detail}", flush=True)
    return res


def purge_expired_tasks(days: int | None = None, *, delete_files: bool = True, cleanup_temp: bool = True) -> dict:
    """按 retention_days 清理过期数据（已完成 / 失败 / 已取消且创建时间早于阈值的任务）。

    清理内容：
    1. 过期终态任务记录（含其每文件进度 task_files）；
    2. 过期任务在文件库中登记的产物：删除文件库记录与磁盘文件（delete_files=True）；
    3. 过期任务遗留的夸克网盘临时转存目录（options.quark_temp_fid → 用任务创建者 Cookie 调用清理接口）；
    4. 遗留的 `.part` / `.ytdl` / `.temp` 未完成临时文件（downloads 下超过 24 小时未修改）；
    5. 下载目录 `.metadata` 中超过保留期的 `.torrent` 缓存；
    6. 过期会话（sessions）与明显陈旧（早于 retention+1 天）的解析记录。
    不触碰进行中/排队任务；返回各清理计数。days 缺省取全局设置，非法值回退 30 天。
    """
    from .models import FileItem as _FI
    from .models import ParseRecord as _PR
    from .models import Setting as _ST
    from .models import Session as _Sess

    cfg = get_settings()
    try:
        d = int(days if days is not None else cfg.get("retention_days", 30))
    except Exception:
        d = 30
    d = max(1, d)
    now = dt.datetime.now(dt.timezone.utc)
    cutoff = now - dt.timedelta(days=d)
    root = Path(cfg.get("download_root") or DOWNLOAD_DIR)
    removed = 0
    removed_files = 0
    removed_disk = 0
    removed_links = 0
    cleaned_temp_dirs = 0
    removed_part = 0
    removed_meta = 0
    removed_parse_records = 0
    removed_sessions = 0
    errors: list[str] = []

    with SessionLocal() as db:
        rows = db.scalars(
            select(Task).where(
                Task.status.in_(["completed", "failed", "cancelled"]),
                Task.created_at < cutoff,
            )
        ).all()
        for t in rows:
            # 仅清理当前未在执行/未被引用的任务（防与调度竞态）
            with _tasks_lock:
                if t.id in _running and _running[t.id].get("alive"):
                    continue
            # 1a) 夸克遗留网盘临时目录清理（尽力而为）
            q_temp_fid = None
            if cleanup_temp:
                try:
                    q_temp_fid = (t.options or {}).get("quark_temp_fid")
                except Exception:
                    q_temp_fid = None
            if q_temp_fid:
                try:
                    from .cookie_store import resolve_cookie_for_user_id

                    q_cookie = resolve_cookie_for_user_id("quark", t.created_by, factory=SessionLocal)
                    from .adapters import quark as quark_adapter

                    if quark_adapter.cleanup_temp_dir_by_fid(q_cookie, q_temp_fid):
                        cleaned_temp_dirs += 1
                        opts = dict(t.options or {})
                        opts.pop("quark_temp_fid", None)
                        t.options = opts
                except Exception as e:
                    errors.append(f"清理夸克临时目录失败({t.id}): {str(e)[:80]}")
            # 1b) 过期任务的每文件进度记录
            db.execute(sa_delete(TaskFile).where(TaskFile.task_id == t.id))
            # 1c) 过期任务的文件库产物：删除记录与磁盘文件（delete_files=True）
            linked = db.scalars(select(_FI).where(_FI.task_id == t.id)).all()
            for f in linked:
                if not delete_files:
                    f.task_id = None
                    removed_links += 1
                    continue
                p = None
                try:
                    p = _safe_under(root, f.rel_path)
                except Exception:
                    p = None
                db.delete(f)
                removed_files += 1
                if p is not None:
                    try:
                        if p.exists() and p.is_file():
                            p.unlink()
                            removed_disk += 1
                    except Exception as e:
                        errors.append(f"删除磁盘文件失败({f.rel_path}): {str(e)[:80]}")
            db.delete(t)
            removed += 1
        # 2) 孤儿文件库记录：未关联任务且早于阈值（如历史手动删任务遗留），同样按 retention 清理
        if delete_files:
            orphans = db.scalars(select(_FI).where(_FI.created_at < cutoff)).all()
            for f in orphans:
                if f.task_id:
                    continue  # 仍关联任务（未过期）→ 保留
                p = None
                try:
                    p = _safe_under(root, f.rel_path)
                except Exception:
                    p = None
                db.delete(f)
                removed_files += 1
                if p is not None:
                    try:
                        if p.exists() and p.is_file():
                            p.unlink()
                            removed_disk += 1
                    except Exception as e:
                        errors.append(f"删除孤儿磁盘文件失败({f.rel_path}): {str(e)[:80]}")
        # 3) 过期解析记录（仅清理明显早于保留期的陈旧记录，避免记录无限膨胀）
        try:
            if d >= 3:
                pres = db.scalars(select(_PR).where(_PR.created_at < now - dt.timedelta(days=d + 1))).all()
                for pr in pres:
                    db.delete(pr)
                    removed_parse_records += 1
        except Exception:
            pass
        # 4) 过期会话清理
        try:
            sres = db.scalars(select(_Sess).where(_Sess.expires_at < now)).all()
            for ss in sres:
                db.delete(ss)
                removed_sessions += 1
        except Exception:
            pass
        db.commit()

    # 5) 遗留未完成临时文件：downloads 下超过 24 小时未修改的 .part / .ytdl / .temp 视为遗留
    if cleanup_temp and root.exists():
        for ext in ("*.part", "*.ytdl", "*.temp"):
            for p in list(root.rglob(ext)):
                try:
                    if not p.is_file():
                        continue
                    mtime = dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc)
                    if mtime < now - dt.timedelta(hours=24):
                        p.unlink()
                        removed_part += 1
                except Exception as e:
                    errors.append(f"清理临时文件失败({p.name}): {str(e)[:80]}")
        # 6) .metadata 中的过期 .torrent 缓存（超过保留期未修改）
        meta_dir = root / ".metadata"
        if meta_dir.exists():
            for tf in list(meta_dir.glob("*.torrent")):
                try:
                    mtime = dt.datetime.fromtimestamp(tf.stat().st_mtime, dt.timezone.utc)
                    if mtime < cutoff:
                        tf.unlink()
                        removed_meta += 1
                except Exception:
                    pass

    return {
        "days": d,
        "cutoff": cutoff.isoformat(),
        "removed_tasks": removed,
        "removed_files": removed_files,
        "removed_disk_files": removed_disk,
        "removed_files_links": removed_links,  # 兼容旧字段（未删除文件时解除关联计数）
        "cleaned_temp_dirs": cleaned_temp_dirs,
        "removed_part_files": removed_part,
        "removed_metadata_torrents": removed_meta,
        "removed_parse_records": removed_parse_records,
        "removed_sessions": removed_sessions,
        "errors": errors[:10],
    }


def _safe_under(root: Path, rel_path: str) -> Path:
    """解析 rel_path 并确保位于 root 内（防路径穿越）；越界抛 ValueError。"""
    base = root.resolve()
    target = (base / str(rel_path or "")).resolve()
    if target != base and base not in target.parents:
        raise ValueError("path escapes download root")
    return target


def start_scheduler() -> None:
    recover_on_startup()
    try:
        healed = _self_heal_bilibili_files()
        if healed:
            print(f"[scheduler] 自愈补登记 B 站产物 {healed} 个", flush=True)
    except Exception:
        import traceback

        traceback.print_exc()
    # 启动后延迟巡检一次自动清理（不阻塞启动；避免测试/短生命周期进程误清理）
    def _startup_purge() -> None:
        try:
            if AUTO_PURGE_GRACE_SEC > 0:
                time.sleep(AUTO_PURGE_GRACE_SEC)
            auto_purge_tick(force_window=True)
        except Exception:
            import traceback

            traceback.print_exc()

    threading.Thread(target=_startup_purge, daemon=True, name="linkhub-startup-purge").start()
    th = threading.Thread(target=scheduler_loop, daemon=True, name="linkhub-scheduler")
    th.start()


# ---------- 磁盘空间 ----------
def disk_free_bytes(path: str) -> int:
    import shutil

    try:
        total, used, free = shutil.disk_usage(path)
        return free
    except Exception:
        # 路径不可用（如跨系统迁移后的失效路径）时回退到默认下载目录
        try:
            total, used, free = shutil.disk_usage(str(DOWNLOAD_DIR))
            return free
        except Exception:
            return 0


def check_disk_space(need_bytes: float) -> tuple[bool, str]:
    root = get_settings().get("download_root") or str(DOWNLOAD_DIR)
    free = disk_free_bytes(root)
    if free < max(need_bytes * 1.05, 1024 * 1024 * 100):
        return False, f"磁盘空间不足：剩余 {_fmt_size(free)}，需要 {_fmt_size(need_bytes)}"
    return True, "ok"


def _fmt_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}PB"
