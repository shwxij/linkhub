# 全局配置：路径、引擎、会话工厂
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

BASE_DIR = Path(__file__).resolve().parent.parent.parent  # 项目根
LEGACY_DATA_DIR = BASE_DIR / "data"
LEGACY_DOWNLOAD_DIR = BASE_DIR / "downloads"


def resolve_runtime_dirs(
    base_dir: Path,
    env: dict | None = None,
    is_windows: bool | None = None,
    workspace_dir: str = "/workspace",
) -> tuple[Path, Path, Path | None]:
    """解析 (DATA_DIR, DOWNLOAD_DIR, RUNTIME_DIR)。

    云端发布（沙箱工作区 /workspace）时，data/ 与 downloads/ 会被每次发布上传的本地同名目录覆盖，
    导致线上数据库（含用户保存的加密 Cookie、任务记录）与下载产物在重新发布后丢失。
    因此云端默认把运行时数据放到发布包之外的持久目录 /workspace/runtime：
    - 只有 `/workspace` 目录存在、非 Windows、且项目根就是 /workspace 时才启用（本机不受影响）；
    - `LINKHUB_DATA_DIR` / `LINKHUB_DOWNLOAD_DIR` 环境变量优先级最高；
    - 可用 `LINKHUB_RUNTIME_DIR` 显式指定运行时根目录（云端与测试用）。
    """
    env = os.environ if env is None else env
    win = (os.name == "nt") if is_windows is None else is_windows
    runtime: Path | None = None
    rt_env = str(env.get("LINKHUB_RUNTIME_DIR") or "").strip()
    if rt_env:
        runtime = Path(rt_env)
    elif not win and Path(workspace_dir).is_dir():
        try:
            if Path(base_dir).resolve() == Path(workspace_dir).resolve():
                runtime = Path(workspace_dir) / "runtime"
        except Exception:
            runtime = None
    data_env = str(env.get("LINKHUB_DATA_DIR") or "").strip()
    dl_env = str(env.get("LINKHUB_DOWNLOAD_DIR") or "").strip()
    data_dir = Path(data_env) if data_env else (runtime / "data" if runtime else base_dir / "data")
    dl_dir = Path(dl_env) if dl_env else (runtime / "downloads" if runtime else base_dir / "downloads")
    return data_dir, dl_dir, runtime


DATA_DIR, DOWNLOAD_DIR, RUNTIME_DIR = resolve_runtime_dirs(BASE_DIR)
BIN_DIR = BASE_DIR / "bin"  # 内置 aria2c.exe 等
LOG_DIR = DATA_DIR / "logs"

for d in (DATA_DIR, DOWNLOAD_DIR, LOG_DIR):
    d.mkdir(parents=True, exist_ok=True)


def _migrate_legacy_runtime_data() -> None:
    """云端首次启用 runtime 目录时，把旧版随发布包携带的 data/（DB + 加密密钥）与 downloads/ 迁移过去。

    只执行一次（成功后写 runtime/.migrated 标记）；之后重新发布不会再触碰 runtime 数据。
    任何失败只打印提示不阻塞启动。
    """
    if RUNTIME_DIR is None or os.environ.get("LINKHUB_DATA_DIR") or os.environ.get("LINKHUB_DOWNLOAD_DIR"):
        return
    marker = RUNTIME_DIR / ".migrated"
    if marker.exists():
        return
    try:
        legacy_db = LEGACY_DATA_DIR / "linkhub.db"
        new_db = DATA_DIR / "linkhub.db"
        if legacy_db.is_file() and not new_db.exists():
            shutil.copy2(legacy_db, new_db)
        legacy_key = LEGACY_DATA_DIR / ".secret_key"
        new_key = DATA_DIR / ".secret_key"
        if legacy_key.is_file() and not new_key.exists():
            shutil.copy2(legacy_key, new_key)
        legacy_logs = LEGACY_DATA_DIR / "logs"
        if legacy_logs.is_dir() and LOG_DIR != legacy_logs:
            for f in legacy_logs.glob("*"):
                dst = LOG_DIR / f.name
                if f.is_file() and not dst.exists():
                    try:
                        shutil.copy2(f, dst)
                    except Exception:
                        pass
        if LEGACY_DOWNLOAD_DIR.is_dir() and LEGACY_DOWNLOAD_DIR.resolve() != DOWNLOAD_DIR.resolve():
            # 迁移旧下载产物（保留已有文件，不覆盖 runtime 中已存在的同名文件）
            for src in LEGACY_DOWNLOAD_DIR.rglob("*"):
                rel = src.relative_to(LEGACY_DOWNLOAD_DIR)
                dst = DOWNLOAD_DIR / rel
                try:
                    if src.is_dir():
                        dst.mkdir(parents=True, exist_ok=True)
                    elif not dst.exists():
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, dst)
                except Exception:
                    pass
        marker.write_text("ok\n", encoding="utf-8")
    except Exception as e:  # pragma: no cover
        print(f"[linkhub] runtime 数据迁移失败（不影响启动）: {e}", flush=True)


_migrate_legacy_runtime_data()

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
ALLOWED_DOUYIN_DOMAINS = {"douyin.com", "www.douyin.com", "m.douyin.com", "v.douyin.com", "iesdouyin.com", "www.iesdouyin.com"}
ALLOWED_QUARK_DOMAINS = {"pan.quark.cn", "pan.baidu.com"}  # 实际仅实现夸克
# 微信视频号：仅允许公开分享链接（https://weixin.qq.com/sph/xxx），由适配器做精确路径校验
ALLOWED_SPH_DOMAINS = {"weixin.qq.com"}
