# BT 适配器：aria2 JSON-RPC（仅本机 127.0.0.1）
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from pathlib import Path

import httpx

from ..config import ARIA2_RPC_PORT, ARIA2_RPC_SECRET, DOWNLOAD_DIR
from ..security import sanitize_filename

from .. import config as _config

RPC_URL = f"http://127.0.0.1:{ARIA2_RPC_PORT}/jsonrpc"


class BTAdapterError(Exception):
    pass


_proc: subprocess.Popen | None = None


def _aria2c_bin() -> str | None:
    """运行时解析 aria2c 路径：优先 config 现值；为空时（如云端启动后才自举成功）重新探测。"""
    p = getattr(_config, "ARIA2C_PATH", None)
    if p:
        return p
    try:
        from ..aria2_bootstrap import apply_linux_bootstrap

        p = apply_linux_bootstrap(log_fn=lambda m: print(f"[aria2-bootstrap] {m}", flush=True))
    except Exception:
        p = None
    if not p:
        p = _config.find_aria2c()
        _config.ARIA2C_PATH = p
    return p


def ensure_aria2_running() -> bool:
    """确保本机 aria2 RPC 可用；不可用则启动内置 aria2c（仅监听 127.0.0.1）。"""
    if _rpc_ping():
        return True
    aria2c_path = _aria2c_bin()
    if not aria2c_path:
        raise BTAdapterError(
            "未找到 aria2c。请安装 aria2（https://aria2.github.io/）并放入 PATH 或项目 bin 目录。"
        )
    global _proc
    # 启动（参数数组，无 shell 拼接）
    conf_dir = DOWNLOAD_DIR / ".aria2"
    conf_dir.mkdir(parents=True, exist_ok=True)
    session_file = conf_dir / "session.txt"
    args = [
        aria2c_path,
        "--enable-rpc",
        f"--rpc-listen-port={ARIA2_RPC_PORT}",
        "--rpc-listen-all=false",  # 仅本机回环，绝不暴露公网
        f"--rpc-secret={ARIA2_RPC_SECRET}",
        "--rpc-max-request-size=16M",
        f"--dir={DOWNLOAD_DIR}",
        f"--save-session={session_file}",
        "--save-session-interval=10",
        "--bt-max-peers=80",
        "--bt-request-peer-speed-limit=10M",
        "--seed-time=0",  # 完成后停止做种
        "--bt-detach-seed-only=true",
        "--max-connection-per-server=8",
        "--split=8",
        "--min-split-size=1M",
        "--allow-overwrite=false",
        "--auto-file-renaming=true",
        "--disk-cache=64M",
        "--file-allocation=none",
        "--quiet=true",
        "--enable-color=false",
    ]
    if session_file.exists():
        args.append(f"--input-file={session_file}")
    else:
        args.append("--continue=true")
    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    _proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=creationflags)
    # 等待 RPC 就绪
    for _ in range(50):
        time.sleep(0.2)
        if _rpc_ping():
            return True
    raise BTAdapterError("aria2 启动失败，请检查端口占用或防火墙")


def _rpc_ping() -> bool:
    try:
        r = _rpc_call("aria2.getVersion", [])
        return bool(r.get("version"))
    except Exception:
        return False


def _rpc_call(method: str, params: list) -> dict:
    payload = {"jsonrpc": "2.0", "id": f"linkhub{int(time.time()*1000)}", "method": method, "params": [f"token:{ARIA2_RPC_SECRET}"] + params}
    r = httpx.post(RPC_URL, json=payload, timeout=30)
    data = r.json()
    if "error" in data:
        raise BTAdapterError(f"aria2 RPC 错误: {data['error'].get('message')}")
    return data.get("result", {})


def add_magnet(magnet: str, download_dir: str, select_files: list[int] | None = None, speed_limit_kbps: int = 0, infohash: str = "") -> str:
    """添加磁力任务，返回 aria2 gid。"""
    ensure_aria2_running()
    if not infohash:
        from ..link_parser import magnet_info

        try:
            infohash = magnet_info(magnet).get("btih", "")
        except Exception:
            infohash = ""
    purge_infohash(infohash)
    opts = {"dir": str(Path(download_dir).resolve())}
    if speed_limit_kbps > 0:
        opts["max-download-limit"] = f"{speed_limit_kbps}K"
    gid = _rpc_call("aria2.addUri", [[magnet], opts])
    return gid


def add_torrent_file(torrent_path: str, download_dir: str, select_files: list[int] | None = None, speed_limit_kbps: int = 0, infohash: str = "") -> str:
    """添加本地 .torrent 文件任务（自动清理同 infoHash 存量任务）。"""
    ensure_aria2_running()
    if not infohash:
        try:
            from ..torrent_util import torrent_infohash

            infohash = torrent_infohash(torrent_path)
        except Exception:
            infohash = ""
    purge_infohash(infohash)
    import base64

    raw = Path(torrent_path).read_bytes()
    if len(raw) > 20 * 1024 * 1024:
        raise BTAdapterError("种子文件超过 20MB 限制")
    opts = {"dir": str(Path(download_dir).resolve())}
    if speed_limit_kbps > 0:
        opts["max-download-limit"] = f"{speed_limit_kbps}K"
    gid = _rpc_call("aria2.addTorrent", [base64.b64encode(raw).decode(), [], opts])
    return gid


def fetch_metadata(magnet: str, meta_dir: str, timeout: float = 30.0) -> dict:
    """两阶段获取磁链元数据：
    1) bt-metadata-only + bt-save-metadata 保存 .torrent
    2) 用 .torrent 读取真实文件列表（不实际下载数据）
    返回 {name, infohash, torrent_path, total_size, files}
    超时返回 {"pending": True, "gid": ...}（调用方可继续取消）。
    """
    ensure_aria2_running()
    from ..link_parser import magnet_info

    info = magnet_info(magnet)
    ih = (info.get("btih") or "").lower()
    md = Path(meta_dir)
    md.mkdir(parents=True, exist_ok=True)
    torrent_path = md / f"{ih}.torrent"
    # 若已有缓存 torrent，直接使用（用 .torrent 暂存避免重复 DHT 查询）
    if not torrent_path.exists():
        opts = {"dir": str(md.resolve()), "bt-metadata-only": "true", "bt-save-metadata": "true"}
        gid = _rpc_call("aria2.addUri", [[magnet], opts])
        deadline = time.time() + timeout
        while time.time() < deadline:
            if torrent_path.exists():
                break
            time.sleep(0.5)
        # 清理元数据任务：forceRemove + 彻底删除结果
        try:
            _rpc_call("aria2.forceRemove", [gid])
        except BTAdapterError:
            pass
        try:
            _rpc_call("aria2.removeDownloadResult", [gid])
        except Exception:
            pass
        if not torrent_path.exists():
            return {"pending": True, "gid": gid, "infohash": ih, "name": info.get("name") or ""}
    # 用 torrent 读取文件列表：加到临时任务后立刻移除并彻底删除结果（不数据下载）
    probe_gid = add_torrent_file_raw(str(torrent_path), str(md), infohash="")
    st = None
    for _ in range(30):
        st = status(probe_gid)
        if not st["metadata_pending"] and st["files"]:
            break
        time.sleep(0.2)
    st = st or {"files": [], "name": "", "total": 0}
    # 清理探测任务：pause 后 remove，再 removeDownloadResult 彻底删除 stopped 结果
    for m in ("aria2.forcePause", "aria2.pause"):
        try:
            _rpc_call(m, [probe_gid])
            break
        except Exception:
            continue
    for m in ("aria2.forceRemove", "aria2.remove"):
        try:
            _rpc_call(m, [probe_gid])
            break
        except Exception:
            continue
    for _ in range(10):
        try:
            _rpc_call("aria2.removeDownloadResult", [probe_gid])
            break
        except Exception:
            time.sleep(0.2)
    files = [f for f in st["files"] if not f["path"].endswith(".aria2") and "[METADATA]" not in f["path"]]
    return {
        "name": st.get("name") or info.get("name") or ih,
        "infohash": ih,
        "torrent_path": str(torrent_path),
        "total_size": st.get("total") or sum(f["length"] for f in files),
        "files": [{"index": f["index"], "name": Path(f["path"]).name, "size": f["length"]} for f in files],
    }


def purge_infohash(infohash: str, remove_results_only: bool = True) -> None:
    """清理 aria2 中同 infoHash 的存量任务。
    - remove_results_only=True（默认）：仅清理「已停止」结果（removeDownloadResult），
      不影响正在活动/等待的任务，也不会误删刚添加的新任务；
    - False：同时移除活动/等待/已停止任务（用于重试时清场）。
    """
    if not infohash:
        return
    ih = infohash.lower()
    # 已停止列表：清理结果
    try:
        rows = _rpc_call("aria2.tellStopped", [0, 200, ["gid", "infoHash"]]) or []
        for r in rows:
            if (r.get("infoHash") or "").lower() == ih and r.get("gid"):
                try:
                    _rpc_call("aria2.removeDownloadResult", [r["gid"]])
                except Exception:
                    pass
    except Exception:
        pass
    if remove_results_only:
        return
    for method, params in (("aria2.tellActive", [["gid", "infoHash"]]), ("aria2.tellWaiting", [0, 200, ["gid", "infoHash"]])):
        try:
            rows = _rpc_call(method, params) or []
        except Exception:
            continue
        for r in rows:
            if (r.get("infoHash") or "").lower() == ih and r.get("gid"):
                try:
                    _rpc_call("aria2.forceRemove", [r["gid"]])
                except Exception:
                    pass
                try:
                    _rpc_call("aria2.removeDownloadResult", [r["gid"]])
                except Exception:
                    pass


def add_torrent_file_raw(torrent_path: str, download_dir: str, infohash: str = "") -> str:
    """清理同 infoHash 存量后添加 torrent（内部使用）。"""
    ensure_aria2_running()
    purge_infohash(infohash)
    import base64

    raw = Path(torrent_path).read_bytes()
    if len(raw) > 20 * 1024 * 1024:
        raise BTAdapterError("种子文件超过 20MB 限制")
    opts = {"dir": str(Path(download_dir).resolve())}
    return _rpc_call("aria2.addTorrent", [base64.b64encode(raw).decode(), [], opts])


def select_files(gid: str, indices: list[int]) -> None:
    """选择要下载的文件索引（aria2 通过 select-file）。"""
    _rpc_call("aria2.changeOption", [gid, {"select-file": ",".join(str(i) for i in indices)}])


def find_gid_by_infohash(infohash: str) -> str | None:
    """在 aria2 的活动/等待/已停止列表中按 infoHash 查找可用的 gid（用于重启接管）。
    仅接受 active/waiting/paused/complete 状态；(removed/error) 等已终止结果不能接管，否则新任务会立即被判定为失败。
    """
    ih = infohash.lower()
    accepted = {"active", "waiting", "paused", "complete"}
    try:
        for method, params in (
            ("aria2.tellActive", [["gid", "infoHash", "status"]]),
            ("aria2.tellWaiting", [0, 100, ["gid", "infoHash", "status"]]),
            ("aria2.tellStopped", [0, 100, ["gid", "infoHash", "status"]]),
        ):
            rows = _rpc_call(method, params) or []
            for r in rows:
                if (r.get("infoHash") or "").lower() == ih and (r.get("status") or "") in accepted and r.get("gid"):
                    return r.get("gid")
    except Exception:
        pass
    return None


def status_by_gid_or_none(gid: str) -> dict | None:
    try:
        return status(gid)
    except Exception:
        return None


def status(gid: str) -> dict:
    """查询任务状态（含文件列表与进度）。"""
    info = _rpc_call("aria2.tellStatus", [gid, ["gid", "status", "totalLength", "completedLength", "downloadSpeed", "files", "errorMessage", "dir", "bittorrent", "connections", "followedBy", "infoHash", "errorCode"]])
    files = []
    for f in info.get("files", []):
        files.append({
            "index": int(f.get("index", 0)),
            "path": f.get("path", ""),
            "selected": f.get("selected") != "false",
            "length": int(f.get("length", 0)),
            "completed": int(f.get("completedLength", 0)),
        })
    total = int(info.get("totalLength", 0))
    completed = int(info.get("completedLength", 0))
    bt = info.get("bittorrent") or {}
    name = (bt.get("info") or {}).get("name") or ""
    # 元数据阶段：无文件、或文件全部是 [METADATA] / .aria2 控制文件
    metadata_pending = info.get("status") in ("active", "waiting") and (
        len(files) == 0 or all(("[METADATA]" in f["path"]) or f["path"].endswith(".aria2") for f in files)
    )
    return {
        "gid": gid,
        "status": info.get("status"),  # active / waiting / paused / complete / error / removed
        "total": total,
        "completed": completed,
        "progress": (completed / total * 100) if total else 0,
        "speed": int(info.get("downloadSpeed", 0)),
        "files": files,
        "name": name,
        "error": info.get("errorMessage") or None,
        "error_code": info.get("errorCode"),
        "metadata_pending": metadata_pending,
        "dir": info.get("dir"),
        "connections": info.get("connections"),
        "followed_by": info.get("followedBy") or [],
        "info_hash": info.get("infoHash"),
    }


def pause(gid: str) -> None:
    _rpc_call("aria2.pause", [gid])


def unpause(gid: str) -> None:
    _rpc_call("aria2.unpause", [gid])


def remove(gid: str) -> None:
    """移除任务（含未完成文件由调用方清理）。"""
    try:
        _rpc_call("aria2.remove", [gid])
    except BTAdapterError:
        try:
            _rpc_call("aria2.forceRemove", [gid])
        except BTAdapterError:
            pass


def remove_download_files(gid: str) -> list[str]:
    """取消/删除任务：先移出 aria2（不删数据），再清理未完成数据与控制文件。"""
    removed: list[str] = []
    paths: list[str] = []
    try:
        st = status(gid)
        paths = [f["path"] for f in st["files"] if f.get("path")]
    except Exception:
        paths = []
    # 先把 aria2 任务停掉并删除结果
    try:
        _rpc_call("aria2.forceRemove", [gid])
    except Exception:
        pass
    try:
        _rpc_call("aria2.removeDownloadResult", [gid])
    except Exception:
        pass
    # 清理文件（含 .aria2 控制文件与未完成数据）
    for p in paths:
        pp = Path(p)
        for cand in (pp, Path(str(pp) + ".aria2")):
            try:
                if cand.exists() and cand.is_file():
                    cand.unlink()
                    removed.append(str(cand))
            except Exception:
                pass
    # 清理空目录（自底向上）
    for p in paths:
        try:
            d = Path(p).parent
            if d.exists() and d.is_dir() and not any(d.iterdir()):
                d.rmdir()
        except Exception:
            pass
    return removed
