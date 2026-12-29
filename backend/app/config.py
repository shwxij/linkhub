# 全局配置：路径、引擎、会话工厂
from __future__ import annotations

import os
import sys
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

BASE_DIR = Path(__file__).resolve().parent.parent.parent  # 项目根
DATA_DIR = Path(os.environ.get("LINKHUB_DATA_DIR", BASE_DIR / "data"))
DOWNLOAD_DIR = Path(os.environ.get("LINKHUB_DOWNLOAD_DIR", BASE_DIR / "downloads"))
BIN_DIR = BASE_DIR / "bin"  # 内置 aria2c.exe 等
LOG_DIR = DATA_DIR / "logs"

for d in (DATA_DIR, DOWNLOAD_DIR, LOG_DIR):
    d.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "linkhub.db"

ENGINE = create_engine(
    f"sqlite:///{DB_PATH}",
    connect_args={"check_same_thread": False, "timeout": 30},
    pool_pre_ping=True,
)

SessionLocal = sessionmaker(bind=ENGINE, expire_on_commit=False, autoflush=False)

# yt-dlp：优先 venv 内安装，其次系统 PATH
def _is_windows() -> bool:
    return os.name == "nt"


def _bin_names(base: str) -> list[str]:
    """按当前操作系统选择可执行文件候选名（避免把仓库里 Windows 的 .exe 误判为 Linux 可用）。"""
    return [f"{base}.exe", base] if _is_windows() else [base]


def find_ytdlp() -> str | None:
    candidates = [
        BASE_DIR / ".venv" / "Scripts" / "yt-dlp.exe",
        BASE_DIR / ".venv" / "bin" / "yt-dlp",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    # 系统 PATH
    import shutil

    return shutil.which("yt-dlp") or (shutil.which("yt-dlp.exe") if _is_windows() else None)


def _aria2_runnable(p: str) -> bool:
    """非 Windows 下运行 aria2c --version 确认可用（缺动态库/架构失配均判为不可用）。"""
    if _is_windows():
        return True
    import os as _os
    import subprocess as _sp

    if not (p and _os.path.isfile(p) and _os.access(p, _os.X_OK)):
        return False
    try:
        lib_dir = _os.path.join(_os.path.dirname(_os.path.abspath(p)), "lib")
        env = dict(_os.environ)
        prev = env.get("LD_LIBRARY_PATH", "")
        if _os.path.isdir(lib_dir) and lib_dir not in prev.split(":"):
            env["LD_LIBRARY_PATH"] = f"{lib_dir}:{prev}" if prev else lib_dir
        r = _sp.run([p, "--version"], capture_output=True, timeout=15, env=env)
        return r.returncode == 0
    except Exception:
        return False


def find_aria2c() -> str | None:
    import shutil

    # 先看系统 PATH（Linux 沙箱若预装了 Linux 版 aria2c，优先使用；Windows 仓库内置 bin/aria2c.exe）
    p = shutil.which("aria2c")
    if p and _aria2_runnable(p):
        return p
    for name in _bin_names("aria2c"):
        c = BIN_DIR / name
        if c.exists():
            # 非 Windows 上不认 bin/aria2c.exe（即便文件名匹配也要确认不是 Windows PE 容器里的）
            if name.endswith(".exe") and not _is_windows():
                continue
            if _aria2_runnable(str(c)):
                return str(c)
    # Linux 自举目录（云端首次需要时由 aria2_bootstrap 安装到此目录，跨重启复用）
    if not _is_windows():
        boot = DATA_DIR / "bin" / "aria2" / "aria2c"
        if _aria2_runnable(str(boot)):
            return str(boot)
    return None


def find_ffmpeg() -> str | None:
    import shutil

    p = shutil.which("ffmpeg")
    if p:
        return p
    for name in _bin_names("ffmpeg"):
        c = BIN_DIR / name
        if c.exists():
            if name.endswith(".exe") and not _is_windows():
                continue
            return str(c)
    return None


YTDLP_PATH = find_ytdlp()
ARIA2C_PATH = find_aria2c()
FFMPEG_PATH = find_ffmpeg()

# aria2 RPC（仅本机）
ARIA2_RPC_PORT = int(os.environ.get("LINKHUB_ARIA2_PORT", "6800"))
ARIA2_RPC_SECRET = os.environ.get("LINKHUB_ARIA2_SECRET", "linkhub-local-secret")

# 允许解析的域名白名单（BT 磁链不受限，走 DHT）
ALLOWED_BILI_DOMAINS = {"bilibili.com", "www.bilibili.com", "b23.tv", "m.bilibili.com"}
ALLOWED_QUARK_DOMAINS = {"pan.quark.cn", "pan.baidu.com"}  # 实际仅实现夸克
