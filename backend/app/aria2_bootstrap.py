# Linux 云端 aria2 自举：项目仅内置 Windows 的 bin/aria2c.exe，云沙箱（Linux）默认没有 aria2c。
# 本模块在启动时自动为 Linux 环境准备可用的 aria2c：
#   1) PATH 已有 aria2c → 直接用；
#   2) 缓存目录 DATA_DIR/bin/aria2/aria2c 可用 → 复用；
#   3) apt-get install -y aria2（Debian/Ubuntu 系，静默、带超时）；
#   4) 不可用（无 root/无 apt/无网络）→ 从 Debian 镜像下载 aria2 与 libaria2-0 的 .deb，
#      解析 ar 归档与 data.tar.xz，提取 usr/bin/aria2c 与 libaria2.so.0 到 DATA_DIR/bin/aria2/。
# 架构按 platform.machine() 映射（x86_64→amd64、aarch64→arm64），失配时不下载。
# 所有失败都记录原因（LAST_RESULT / diagnose），由调用方如实提示，不伪造成功。
from __future__ import annotations

import io
import os
import platform
import shutil
import subprocess
import tarfile
import urllib.request

# 与 Debian 13 (trixie) 之前 ABI 生态对齐的 aria2 版本：libaria2 依赖系统常见的 libxml2.so.2
# （新版 debian-4+b1 需要 libxml2.so.16，旧沙箱没有；debian-3 依赖更保守，实测沙箱可补齐）
_DEB_VER = "1.37.0%2Bdebian-3"
_MIRRORS = [
    "https://mirrors.tuna.tsinghua.edu.cn/debian/pool/main/",
    "https://mirrors.aliyun.com/debian/pool/main/",
    "https://mirrors.ustc.edu.cn/debian/pool/main/",
    "https://deb.debian.org/debian/pool/main/",
]
_ARCH_MAP = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}
_MARKER_NAME = ".aria2_version"  # 缓存版本标记：升级/切换 deb 版本后自动重装

# 最近一次自举结果（供 /api/parse/aria2-diagnose 如实展示：架构、来源、失败原因）
LAST_RESULT: dict = {}
_LAST_EXTRA_ERR: list[str] = []


def _runnable(bin_path: str | None) -> bool:
    """实际执行 aria2c --version 验证可运行（Linux 下缺库/架构失配会失败）。"""
    if not bin_path or os.name == "nt" or not os.path.isfile(bin_path):
        return False
    try:
        lib_dir = os.path.join(os.path.dirname(os.path.abspath(bin_path)), "lib")
        env = dict(os.environ)
        prev = env.get("LD_LIBRARY_PATH", "")
        if os.path.isdir(lib_dir) and lib_dir not in prev.split(":"):
            env["LD_LIBRARY_PATH"] = f"{lib_dir}:{prev}" if prev else lib_dir
        r = subprocess.run([bin_path, "--version"], capture_output=True, timeout=15, env=env)
        return r.returncode == 0
    except Exception:
        return False


def _deb_arch() -> str | None:
    return _ARCH_MAP.get(platform.machine().lower())


def _debfiles(arch: str) -> tuple[str, str]:
    return (
        f"aria2_{_DEB_VER}_{arch}.deb",
        f"libaria2-0_{_DEB_VER}_{arch}.deb",
    )


def _is_linux_x86_64() -> bool:
    """兼容旧命名：Linux 且架构为 x86_64/amd64。"""
    return os.name != "nt" and platform.machine().lower() in ("x86_64", "amd64")


def _is_linux_supported() -> bool:
    return os.name != "nt" and _deb_arch() is not None


def _extract_ar(path: bytes) -> dict[str, bytes]:
    """解析 Debian .deb（ar 归档），返回 {name: bytes}。"""
    if path[:8] != b"!<arch>\n":
        raise ValueError("不是有效的 ar/deb 文件")
    off, out = 8, {}
    while off < len(path):
        hdr = path[off : off + 60]
        if len(hdr) < 60:
            break
        name = hdr[0:16].decode("ascii", "replace").strip().rstrip("/")
        size = int(hdr[48:58].decode("ascii").strip())
        out[name] = path[off + 60 : off + 60 + size]
        off += 60 + size + (size % 2)
    return out


def _extract_tar_member(tar_bytes: bytes, suffix: str) -> bytes | None:
    """从 data.tar.xz/.gz 中取指定路径后缀的文件内容。"""
    try:
        tf = tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:*")
    except Exception:
        return None
    for m in tf.getmembers():
        if m.isfile() and m.name.endswith(suffix):
            f = tf.extractfile(m)
            return f.read() if f else None
    return None


def _download(url: str, timeout: float = 90.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "linkhub-aria2-bootstrap/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _download_mirror(path: str, timeout: float = 90.0) -> bytes:
    """按 _MIRRORS 顺序尝试下载相对路径（如 "a/aria2/aria2_xxx.deb"），返回首个成功内容。"""
    last_err: Exception | None = None
    for base in _MIRRORS:
        try:
            return _download(base + path, timeout=timeout)
        except Exception as e:  # noqa: BLE001
            last_err = e
            continue
    raise RuntimeError(f"所有镜像均不可达（{type(last_err).__name__}: {str(last_err)[:100]}）")


# 额外依赖包：沙箱基础库（libxml2.so.2、libcrypto.so.3 等）已具备，仅 libssh2.so.1 常缺；
# 用 Debian 13 的 libssh2-1t64 包补齐。若后续出现新的缺失库，在 _EXTRA_DEBS 追加即可。
_EXTRA_DEBS: dict[str, tuple[str, str]] = {
    # 缺失 soname: (镜像池目录, 文件名模板 {arch})
    "libssh2.so.1": ("libs/libssh2", "libssh2-1t64_1.11.1-1%2Bdeb13u2_{arch}.deb"),
}


def _install_from_deb(dest_dir: str, arch: str | None = None) -> tuple[str, str | None]:
    """从 Debian 镜像下载 aria2 与 libaria2 的 deb，解包到 dest_dir。

    返回 (aria2c 路径, 附加库目录 or None)。
    """
    arch = arch or _deb_arch()
    if not arch:
        raise RuntimeError(f"不支持的 CPU 架构：{platform.machine()}")
    os.makedirs(dest_dir, exist_ok=True)
    f_aria, f_lib = _debfiles(arch)
    aria_deb = _download_mirror("a/aria2/" + f_aria)
    lib_deb = _download_mirror("a/aria2/" + f_lib)
    a_members = _extract_ar(aria_deb)
    l_members = _extract_ar(lib_deb)
    a_data = next((v for k, v in a_members.items() if k.startswith("data.tar")), None)
    l_data = next((v for k, v in l_members.items() if k.startswith("data.tar")), None)
    if not a_data or not l_data:
        raise RuntimeError("deb 包结构异常")
    aria_bin = _extract_tar_member(a_data, "usr/bin/aria2c")
    lib_so = _extract_tar_member(l_data, "libaria2.so.0.0.0") or _extract_tar_member(l_data, "libaria2.so.0")
    if not aria_bin or not lib_so:
        raise RuntimeError("未能从 deb 中提取 aria2c / libaria2.so")
    bin_path = os.path.join(dest_dir, "aria2c")
    with open(bin_path, "wb") as f:
        f.write(aria_bin)
    os.chmod(bin_path, 0o755)
    lib_dir = os.path.join(dest_dir, "lib")
    os.makedirs(lib_dir, exist_ok=True)
    with open(os.path.join(lib_dir, "libaria2.so.0"), "wb") as f:
        f.write(lib_so)
    return bin_path, lib_dir


def _install_extra_lib(soname: str, lib_dir: str, arch: str | None = None) -> bool:
    """按 soname 从 Debian 镜像下载对应 deb，把 .so 文件提取到 lib_dir（补齐缺失动态库）。"""
    spec = _EXTRA_DEBS.get(soname)
    arch = arch or _deb_arch()
    if not spec or not arch:
        _LAST_EXTRA_ERR.append(f"{soname}: 无对应包配置或未知架构")
        return False
    for base_url in _MIRRORS:
        try:
            url = base_url + spec[0] + "/" + spec[1].format(arch=arch)
            m = _extract_ar(_download(url))
            data = next((v for k, v in m.items() if k.startswith("data.tar")), None)
            if not data:
                _LAST_EXTRA_ERR.append(f"{soname}@{base_url}: deb 无 data.tar")
                continue
            tf = tarfile.open(fileobj=io.BytesIO(data), mode="r:*")
            got = False
            for mem in tf.getmembers():
                if not mem.isfile():
                    continue
                base = os.path.basename(mem.name)
                # 提取 soname 对应的实体文件（如 libssh2.so.1.0.1）并写成 soname 文件
                if base == soname or base.startswith(soname + "."):
                    f = tf.extractfile(mem)
                    if not f:
                        continue
                    raw = f.read()
                    with open(os.path.join(lib_dir, soname), "wb") as w:
                        w.write(raw)
                    got = True
            if got:
                return True
            _LAST_EXTRA_ERR.append(f"{soname}@{base_url}: 包内未找到对应 .so")
        except Exception as e:  # noqa: BLE001
            _LAST_EXTRA_ERR.append(f"{soname}@{base_url}: {type(e).__name__}: {str(e)[:100]}")
            continue
    return False


def _ldd_missing(bin_path: str) -> list[str] | None:
    """用 ldd 列出缺失的动态库（Windows 或 ldd 不可用返回 None）。"""
    if os.name == "nt" or not shutil.which("ldd"):
        return None
    try:
        lib_dir = os.path.join(os.path.dirname(os.path.abspath(bin_path)), "lib")
        env = dict(os.environ)
        prev = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = f"{lib_dir}:{prev}" if prev else lib_dir
        r = subprocess.run(["ldd", bin_path], capture_output=True, text=True, timeout=20, env=env)
        out = (r.stdout or "") + (r.stderr or "")
        return [ln.strip() for ln in out.splitlines() if "not found" in ln]
    except Exception:
        return None


def _probe_mirror(timeout: float = 10.0) -> dict:
    """探测各 Debian 镜像可达性（只取前 1KB，避免拉整包）。"""
    arch = _deb_arch() or "amd64"
    path = "a/aria2/" + _debfiles(arch)[0]
    results = []
    for base in _MIRRORS:
        url = base + path
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "linkhub-aria2-bootstrap/1.0", "Range": "bytes=0-1023"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                d = r.read(1024)
            results.append({"url": url, "ok": bool(d), "status": getattr(r, "status", 200), "bytes": len(d)})
        except Exception as e:  # noqa: BLE001
            results.append({"url": url, "ok": False, "error": f"{type(e).__name__}: {str(e)[:120]}"})
    ok = [x for x in results if x.get("ok")]
    return {"ok": bool(ok), "reachable": len(ok), "total": len(results), "results": results}


def ensure_aria2_linux(data_dir: str, log_fn=None) -> tuple[str | None, str | None]:
    """为 Linux 环境确保 aria2c 可用。返回 (路径 or None, 说明 or None)。

    幂等：已有可用文件直接返回；不支持/失败时记录 LAST_RESULT 供诊断，不抛异常。
    """
    if os.name == "nt":
        return None, None
    LAST_RESULT.clear()
    LAST_RESULT.update({"platform": platform.system(), "arch": platform.machine(), "deb_arch": _deb_arch()})
    if not _is_linux_supported():
        LAST_RESULT["reason"] = f"不支持的 CPU 架构：{platform.machine()}"
        return None, LAST_RESULT["reason"]

    dest_dir = os.path.join(data_dir, "bin", "aria2")

    def _ok(p: str | None) -> bool:
        return bool(p) and os.path.isfile(p) and os.access(p, os.X_OK)

    # 已有（系统 PATH 或上次自举缓存）
    existing = shutil.which("aria2c")
    if existing:
        LAST_RESULT.update({"path": existing, "how": "PATH"})
        return existing, "PATH"
    local = os.path.join(dest_dir, "aria2c")
    marker = os.path.join(dest_dir, _MARKER_NAME)
    cached_ver = None
    if os.path.isfile(marker):
        try:
            cached_ver = open(marker, encoding="utf-8").read().strip()
        except Exception:
            cached_ver = None
    # 已有缓存：先验证能否运行；缺库则按需补齐复用（避免镜像限流时反复重新下载）
    if _ok(local):
        missing = _ldd_missing(local) or []
        if not missing and _runnable(local):
            LAST_RESULT.update({"path": local, "how": "cache", "missing_libs": [], "cache_version": cached_ver})
            return local, "cache"
        _LAST_EXTRA_ERR.clear()
        lib_dir = os.path.join(dest_dir, "lib")
        os.makedirs(lib_dir, exist_ok=True)
        for soname in list(missing):
            _install_extra_lib(soname.split("=>")[0].strip(), lib_dir)
        still = _ldd_missing(local) or []
        LAST_RESULT.update({"path": local, "how": "cache+fix", "missing_libs": still,
                            "extra_errors": list(_LAST_EXTRA_ERR)})
        if not still and _runnable(local):
            try:
                with open(marker, "w", encoding="utf-8") as f:
                    f.write(_DEB_VER)
            except Exception:
                pass
            return local, "cache"
        # 仍缺失 → 继续走重新安装流程

    # 1) 尝试 apt-get（Debian/Ubuntu 系；可能无 root、无网络或镜像受限）
    apt_err = None
    try:
        r = subprocess.run(
            ["apt-get", "install", "-y", "-qq", "aria2"],
            capture_output=True,
            timeout=180,
            env={**os.environ, "DEBIAN_FRONTEND": "noninteractive"},
        )
        p = shutil.which("aria2c")
        LAST_RESULT["apt"] = {"rc": r.returncode, "tail": (r.stderr or b"")[-300:].decode("utf-8", "replace")}
        if r.returncode == 0 and p:
            LAST_RESULT.update({"path": p, "how": "apt"})
            return p, "apt"
        apt_err = f"apt-get 返回 {r.returncode}"
    except Exception as e:  # noqa: BLE001
        apt_err = f"{type(e).__name__}: {str(e)[:120]}"
        LAST_RESULT["apt"] = {"error": apt_err}
        if log_fn:
            log_fn(f"apt-get 安装 aria2 不可用: {e}")

    # 2) 从 Debian 镜像下载 deb 解包（需预置 libaria2.so.0）
    try:
        bin_path, lib_dir = _install_from_deb(dest_dir)
        missing = _ldd_missing(bin_path) or []
        # 2b) 缺失的动态库从 Debian 镜像按包补齐（如 libssh2.so.1）
        _LAST_EXTRA_ERR.clear()
        fixed = []
        for soname in list(missing):
            name = soname.split("=>")[0].strip()
            if _install_extra_lib(name, lib_dir):
                fixed.append(name)
        if fixed:
            missing = _ldd_missing(bin_path) or []
        LAST_RESULT.update(
            {"path": bin_path, "how": "deb", "missing_libs": missing, "extra_libs": fixed,
             "extra_errors": list(_LAST_EXTRA_ERR)}
        )
        if missing:
            if log_fn:
                log_fn(f"aria2c 已解包但缺少动态库: {missing}")
            return None, f"aria2c 缺少动态库：{'; '.join(missing)[:200]}"
        if not _runnable(bin_path):
            LAST_RESULT["reason"] = "aria2c 已解包但无法运行（--version 失败）"
            if log_fn:
                log_fn(LAST_RESULT["reason"])
            return None, LAST_RESULT["reason"]
        try:
            with open(os.path.join(dest_dir, _MARKER_NAME), "w", encoding="utf-8") as f:
                f.write(_DEB_VER)
        except Exception:
            pass
        return bin_path, "deb"
    except Exception as e:  # noqa: BLE001
        msg = f"从 Debian 镜像安装 aria2 失败: {type(e).__name__}: {str(e)[:120]}"
        LAST_RESULT["deb"] = msg
        LAST_RESULT["reason"] = f"自动安装 aria2 失败：{msg}（apt：{apt_err}）"
        if log_fn:
            log_fn(msg)
        return None, LAST_RESULT["reason"]


def apply_linux_bootstrap(log_fn=None) -> str | None:
    """启动时调用：Linux 环境下自动准备 aria2c，并把结果写回 config.ARIA2C_PATH。

    返回最终 aria2c 路径（找不到则 None）。不抛异常（安装失败只记录日志，不阻塞启动）。
    失败时清空不可用的 ARIA2C_PATH，避免 env_check 把上一版遗留缓存误报为可用。
    """
    from . import config

    if os.name == "nt":
        return config.ARIA2C_PATH
    try:
        p, how = ensure_aria2_linux(str(config.DATA_DIR), log_fn=log_fn)
        if p:
            # 若 aria2c 位于自建 lib 目录，设置 LD_LIBRARY_PATH 供子进程加载 libaria2.so.0
            lib_dir = os.path.join(str(config.DATA_DIR), "bin", "aria2", "lib")
            if how in ("deb", "cache") and os.path.isdir(lib_dir):
                prev = os.environ.get("LD_LIBRARY_PATH", "")
                if lib_dir not in prev.split(":"):
                    os.environ["LD_LIBRARY_PATH"] = f"{lib_dir}:{prev}" if prev else lib_dir
            config.ARIA2C_PATH = p
            if log_fn:
                log_fn(f"aria2c 已就绪（来源：{how}）：{p}")
            return p
        # 失败：若当前路径来自自举缓存且不可运行，清空以免误报
        cur = getattr(config, "ARIA2C_PATH", None)
        if cur and not _runnable(cur):
            config.ARIA2C_PATH = None
    except Exception as e:  # noqa: BLE001
        LAST_RESULT["reason"] = f"aria2 自举异常：{type(e).__name__}: {str(e)[:150]}"
        if log_fn:
            log_fn(f"aria2 自举异常: {e}")
        config.ARIA2C_PATH = None
    return None


def _lib_probe() -> dict:
    """探测系统已安装的动态库（ldconfig -p），返回 {soname: 是否存在} 查询函数所需数据。"""
    try:
        r = subprocess.run(["ldconfig", "-p"], capture_output=True, text=True, timeout=15)
        libs = set()
        for ln in (r.stdout or "").splitlines():
            ln = ln.strip()
            if "=>" not in ln:
                continue
            name = ln.split("=>")[0].strip()
            # 行首形如 "libxml2.so.2 (libc6,x86-64) => /lib/..."
            name = name.split()[0] if name else ""
            if name:
                libs.add(name)
        return {"ok": True, "count": len(libs), "libs": sorted(libs)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:100]}"}


def selftest() -> dict:
    """从零自检：在临时目录执行完整安装流程（不动现有缓存），验证全新沙箱也能可用。"""
    import tempfile

    tmp = tempfile.mkdtemp(prefix="lh_aria2_selftest_")
    try:
        _LAST_EXTRA_ERR.clear()
        p, how = ensure_aria2_linux(tmp)
        result = {
            "ok": bool(p),
            "how": how,
            "path": p,
            "missing_libs": _ldd_missing(p) if p else None,
            "runnable": _runnable(p) if p else False,
            "last_result": dict(LAST_RESULT),
            "extra_errors": list(_LAST_EXTRA_ERR),
        }
        if p:
            try:
                r = subprocess.run([p, "--version"], capture_output=True, text=True, timeout=15)
                result["version"] = (r.stdout or r.stderr or "").strip().splitlines()[:1]
            except Exception as e:  # noqa: BLE001
                result["version_error"] = f"{type(e).__name__}: {str(e)[:100]}"
        return result
    finally:
        import shutil as _sh
        _sh.rmtree(tmp, ignore_errors=True)


def diagnose() -> dict:
    """只读诊断：返回平台/架构/候选路径/镜像可达性/缺失动态库等，供超管排查云端 aria2 问题。"""
    from . import config

    info: dict = {
        "os": os.name,
        "platform": platform.system(),
        "machine": platform.machine(),
        "deb_arch": _deb_arch(),
        "supported": _is_linux_supported(),
        "deb_ver": _DEB_VER,
        "data_dir": str(config.DATA_DIR),
        "aria2c_path": getattr(config, "ARIA2C_PATH", None),
        "which_aria2c": shutil.which("aria2c"),
        "which_apt_get": shutil.which("apt-get"),
        "which_ldd": shutil.which("ldd"),
        "uid": os.geteuid() if hasattr(os, "geteuid") else None,
        "last_result": dict(LAST_RESULT),
    }
    cand = os.path.join(str(config.DATA_DIR), "bin", "aria2", "aria2c")
    info["cache_exists"] = os.path.isfile(cand)
    info["cache_executable"] = bool(os.path.isfile(cand) and os.access(cand, os.X_OK))
    marker = os.path.join(str(config.DATA_DIR), "bin", "aria2", _MARKER_NAME)
    info["cache_version"] = open(marker, encoding="utf-8").read().strip() if os.path.isfile(marker) else None
    if os.name != "nt":
        info["missing_libs"] = _ldd_missing(cand) if info["cache_exists"] else None
        info["cache_runnable"] = _runnable(cand) if info["cache_exists"] else False
        info["extra_errors"] = list(LAST_RESULT.get("extra_errors") or [])
        lp = _lib_probe()
        if lp.get("ok"):
            info["lib_probe_count"] = lp["count"]
            # 直接查若干关键库是否存在
            keys = ["libxml2.so.2", "libxml2.so.16", "libssh2.so.1", "libcrypto.so.3", "liblzma.so.5",
                    "libgnutls.so.30", "libnettle.so.8", "libgmp.so.10", "libcares.so.2", "libsqlite3.so.0", "libz.so.1"]
            info["key_libs_present"] = {k: (k in lp["libs"]) for k in keys}
        else:
            info["lib_probe_error"] = lp.get("error")
        info["mirror_probe"] = _probe_mirror()
    return info
