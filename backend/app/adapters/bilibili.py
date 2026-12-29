# B站适配器：yt-dlp 封装（解析 + 下载）
from __future__ import annotations

import json
import re

from ..config import ALLOWED_BILI_DOMAINS, FFMPEG_PATH, YTDLP_PATH
from ..security import check_url_allowed


class BiliAdapterError(Exception):
    pass


# 证书校验模式：部分云端/容器环境的系统 CA 库比 certifi 内置包更完整，
# 当默认 certifi 校验失败（CERTIFICATE_VERIFY_FAILED）时，回退系统证书库重试，而不是关闭校验。
_USE_SYSTEM_CERTS = False
_CERT_SETTING_KEY = "bili_cert_mode"


def using_system_certs() -> bool:
    """是否已因证书链问题切换到系统 CA 证书库（优先内存标志，其次 settings 持久化偏好）。"""
    if _USE_SYSTEM_CERTS:
        return True
    try:
        from ..config import SessionLocal
        from ..models import Setting

        with SessionLocal() as db:
            s = db.get(Setting, _CERT_SETTING_KEY)
            if s is not None:
                return bool(json.loads(s.value or "{}").get("use_system"))
    except Exception:
        pass
    return False


def set_use_system_certs(flag: bool) -> None:
    global _USE_SYSTEM_CERTS
    _USE_SYSTEM_CERTS = bool(flag)
    # 持久化到 settings 表，跨进程重启 / 先建任务后下载的场景仍生效
    try:
        from ..config import SessionLocal
        from ..models import Setting

        with SessionLocal() as db:
            s = db.get(Setting, _CERT_SETTING_KEY)
            if s is None:
                s = Setting(key=_CERT_SETTING_KEY, value="{}")
                db.add(s)
            s.value = json.dumps({"use_system": bool(flag)})
            db.commit()
    except Exception:
        pass


_SSL_ERR_HINTS = ("CERTIFICATE_VERIFY_FAILED", "certificate verify failed", "unable to get local issuer")


def _is_cert_error(text: str) -> bool:
    t = (text or "").lower()
    return any(h.lower() in t for h in _SSL_ERR_HINTS)


def _cert_compat_args() -> list[str]:
    """切换 yt-dlp 使用系统 CA 证书库（仍做完整 TLS 校验，仅换受信根证书来源）。"""
    return ["--compat-options", "no-certifi"]


def subprocess_env() -> dict:
    """强制 yt-dlp 子进程以 UTF-8 输出（Windows 下冻结 exe 默认用 GBK/cp936 写管道，中文标题会乱码）。"""
    import os

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env



def decode_output(raw: bytes | str) -> str:
    """稳健解码 yt-dlp 输出：优先 UTF-8，失败则回退系统首选编码（中文 Windows 为 GBK），最后容错替换。"""
    if isinstance(raw, str):
        return raw
    import locale

    candidates = ["utf-8"]
    try:
        pref = locale.getpreferredencoding(False)
        if pref and pref.lower() not in ("utf-8", "utf8"):
            candidates.append(pref)
    except Exception:
        pass
    candidates += ["gbk", "gb18030"]
    for enc in candidates:
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", "replace")


def _ytdlp_bin() -> str:
    if not YTDLP_PATH:
        raise BiliAdapterError("未找到 yt-dlp，请先安装：pip install yt-dlp")
    return YTDLP_PATH


def check_url(url: str) -> None:
    ok, reason = check_url_allowed(url, ALLOWED_BILI_DOMAINS)
    if not ok:
        raise BiliAdapterError(reason)


def _strip_ansi(s: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", s)


def _parse_progress_line(line: str) -> dict | None:
    """解析 yt-dlp 输出中的 [download] 行进度。"""
    m = re.search(
        r"\[download\]\s+(\d+\.?\d*)% of\s+~?\s*([\d.]+)(\w+).*?(\d+\.?\d*)(\w+)/s",
        line,
    )
    if not m:
        return None
    pct = float(m.group(1))
    total = float(m.group(2)) * _unit(m.group(3))
    speed = float(m.group(4)) * _unit(m.group(5))
    return {"pct": pct, "total": total, "speed": speed}


def _unit(u: str) -> float:
    u = u.lower()
    return {"b": 1, "kib": 1024, "k": 1024, "mib": 1024**2, "m": 1024**2, "gib": 1024**3, "g": 1024**3, "tib": 1024**4}.get(u.strip(), 1)


def probe(url: str, cookie: str | None = None) -> dict:
    """解析视频元数据与可用清晰度（不下载）。"""
    check_url(url)
    import subprocess

    base = [
        _ytdlp_bin(),
        "--skip-download",
        "--no-warnings",
        "--no-playlist",
        "--no-progress",
        "--dump-single-json",
        "--socket-timeout", "15",
    ]
    if cookie:
        base += ["--add-headers", f"Cookie: {cookie}"]
    base.append(url)

    def _run(extra: list[str]):
        return subprocess.run(base[:1] + extra + base[1:], capture_output=True, timeout=60, env=subprocess_env())

    extra = _cert_compat_args() if _USE_SYSTEM_CERTS else []
    proc = _run(extra)
    proc.stdout = decode_output(proc.stdout)
    proc.stderr = decode_output(proc.stderr)
    if proc.returncode != 0 and not extra and _is_cert_error(proc.stderr):
        # 默认 certifi 校验失败（云端/容器证书链环境差异）→ 回退系统 CA 库重试（仍校验，不关闭 TLS 验证）
        proc = _run(_cert_compat_args())
        proc.stdout = decode_output(proc.stdout)
        proc.stderr = decode_output(proc.stderr)
        if proc.returncode == 0:
            set_use_system_certs(True)
    if proc.returncode != 0:
        err = _strip_ansi(proc.stderr.strip()[-500:]) or "解析失败"
        if _is_cert_error(err):
            err = f"B站证书校验失败（网络环境证书链异常）：{err[-200:]}"
        raise BiliAdapterError(err)
    try:
        data = json.loads(proc.stdout)
    except Exception:
        raise BiliAdapterError("解析返回数据异常")
    formats = data.get("formats") or []
    # 提取可用视频清晰度（去重，按高度倒序）
    seen_q = set()
    qualities = []
    for f in formats:
        if f.get("vcodec") == "none":
            continue
        h = f.get("height")
        if not h:
            continue
        if h in seen_q:
            continue
        seen_q.add(h)
        qualities.append({
            "id": f.get("format_id"),
            "height": h,
            "label": f"{h}P",
            "ext": f.get("ext"),
            "note": f.get("format_note") or "",
            "need_vip": "会员" in (f.get("format_note") or "") or "大会员" in (f.get("format_note") or ""),
        })
    qualities.sort(key=lambda q: -q["height"])
    # 音频格式
    audio_formats = [
        {"id": f.get("format_id"), "ext": f.get("ext"), "abr": f.get("abr"), "label": f"{f.get('abr') or '?'}k"}
        for f in formats
        if f.get("acodest") != "none" and f.get("vcodec") == "none"
    ] if False else [
        {"id": f.get("format_id"), "ext": f.get("ext"), "abr": f.get("abr"), "label": f"{f.get('abr') or '?'}k"}
        for f in formats
        if f.get("acodec") != "none" and f.get("vcodec") == "none"
    ]
    has_audio_only = bool(audio_formats)
    return {
        "title": data.get("title"),
        "cover": data.get("thumbnail"),
        "duration": data.get("duration"),
        "uploader": data.get("uploader"),
        "qualities": qualities,
        "audio_formats": audio_formats[:8],
        "has_audio_only": has_audio_only,
        "subtitles": list((data.get("subtitles") or {}).keys()),
        "duration_str": _fmt_duration(data.get("duration")),
    }


def _fmt_duration(sec) -> str:
    if not sec:
        return "-"
    sec = int(sec)
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def build_download_args(
    url: str,
    quality_id: str | None = None,
    audio_only: bool = False,
    cookie: str | None = None,
    download_dir: str | None = None,
    speed_limit_kbps: int = 0,
    subtitle_lang: str | None = None,
    use_system_certs: bool | None = None,
) -> list[str]:
    """构造下载命令参数数组（绝不拼接 shell 字符串）。"""
    check_url(url)
    args = [
        _ytdlp_bin(),
        "--no-playlist",
        "--newline",
        "--no-part",
        "--no-continue",
        "--retries", "3",
        "--socket-timeout", "15",
        "-o", f"{download_dir}/%(title).180B.%(ext)s",
    ]
    if use_system_certs is None:
        use_system_certs = _USE_SYSTEM_CERTS
    if use_system_certs:
        # 与解析阶段保持一致：使用系统 CA 库（仍做 TLS 校验），避免云端/容器证书链差异导致下载失败
        args += _cert_compat_args()
    if FFMPEG_PATH:
        args += ["--ffmpeg-location", FFMPEG_PATH]
    if audio_only:
        if FFMPEG_PATH:
            args += ["-x", "--audio-format", "mp3"]
        else:
            # 无 ffmpeg 时不能转码：直接下载原始音频流（通常为 m4a），保证“仅音频”任务不因缺 ffmpeg 失败
            args += ["-f", "bestaudio/best"]
    elif quality_id:
        if FFMPEG_PATH:
            args += ["-f", f"{quality_id}+bestaudio/best"]
        else:
            # 无 ffmpeg 无法合并音视频分离流：退化为单文件最佳格式
            args += ["-f", f"{quality_id}/best"]
    else:
        args += ["-f", "bestvideo*+bestaudio/best" if FFMPEG_PATH else "best"]
    if subtitle_lang:
        args += ["--write-subs", "--sub-langs", subtitle_lang]
    if speed_limit_kbps > 0:
        args += ["-r", f"{speed_limit_kbps}K"]
    if cookie:
        args += ["--add-headers", f"Cookie: {cookie}"]
    args.append(url)
    return args


def probe_progress_callback(line: str) -> dict | None:
    return _parse_progress_line(line)
