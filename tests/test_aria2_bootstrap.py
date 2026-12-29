"""验证：云端 aria2 自举模块（backend/app/aria2_bootstrap.py）的 deb 解析与解包逻辑。

不联网：用 tests/fixtures/aria2 下的 aria2.deb / libaria2.deb / libssh2.deb 作为夹具（不存在则跳过）。
运行： python tests/test_aria2_bootstrap.py
"""
import os
import sys
import tempfile

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT_DIR, "backend"))

from app import aria2_bootstrap as ab  # noqa: E402

PASS = 0
FAIL = 0
FAILURES = []


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        FAILURES.append(f"{name} {extra}")
        print(f"  [FAIL] {name} {extra}")


def main():
    fixtures = os.path.join(ROOT_DIR, "tests", "fixtures", "aria2")
    aria_deb = os.path.join(fixtures, "aria2.deb")
    lib_deb = os.path.join(fixtures, "libaria2.deb")

    # 1) 常量与平台判断
    check("_DEB_VER 使用 URL 编码的 Debian 版本", "%2B" in ab._DEB_VER)
    check("_MIRRORS 含清华/阿里/中科大/deb.debian 多镜像",
          len(ab._MIRRORS) >= 3 and ab._MIRRORS[0].startswith("https://mirrors.tuna.tsinghua.edu.cn/debian/"))
    check("_MIRRORS 包含阿里云镜像回退", any("aliyun.com" in m for m in ab._MIRRORS))
    f_a, f_l = ab._debfiles("amd64")
    check("amd64 deb 文件名正确", f_a.startswith("aria2_") and f_a.endswith("_amd64.deb") and "libaria2-0" in f_l)
    fa2, fl2 = ab._debfiles("arm64")
    check("arm64 deb 文件名正确", fa2.endswith("_arm64.deb") and fl2.endswith("_arm64.deb"))
    check("非 Linux 时 _is_linux_supported 为 False（本机 Windows）", ab._is_linux_supported() is False)
    check("架构映射 x86_64→amd64、aarch64→arm64",
          ab._ARCH_MAP.get("x86_64") == "amd64" and ab._ARCH_MAP.get("aarch64") == "arm64")

    # 2) 非法输入
    try:
        ab._extract_ar(b"not an ar archive")
        check("非法数据抛 ValueError", False)
    except ValueError:
        check("非法数据抛 ValueError", True)
    check("非法 tar 数据返回 None", ab._extract_tar_member(b"garbage", "usr/bin/aria2c") is None)

    # 3) 真实 deb 解析（夹具缺失则跳过，不伪造）
    if not (os.path.isfile(aria_deb) and os.path.isfile(lib_deb)):
        print("  [SKIP] 未找到 data/tmp_aria2/*.deb 夹具，跳过真实 deb 解析用例")
    else:
        with open(aria_deb, "rb") as f:
            a_bytes = f.read()
        with open(lib_deb, "rb") as f:
            l_bytes = f.read()

        a_members = ab._extract_ar(a_bytes)
        l_members = ab._extract_ar(l_bytes)
        check("aria2.deb 含 debian-binary", "debian-binary" in a_members)
        check("aria2.deb 含 data.tar* 成员", any(k.startswith("data.tar") for k in a_members))
        check("libaria2.deb 含 data.tar* 成员", any(k.startswith("data.tar") for k in l_members))

        a_data = next(v for k, v in a_members.items() if k.startswith("data.tar"))
        l_data = next(v for k, v in l_members.items() if k.startswith("data.tar"))
        aria_bin = ab._extract_tar_member(a_data, "usr/bin/aria2c")
        lib_so = ab._extract_tar_member(l_data, "libaria2.so.0.0.0")
        check("从 aria2.deb 提取 usr/bin/aria2c 成功", bool(aria_bin))
        check("aria2c 为 ELF 可执行文件", bool(aria_bin) and aria_bin[:4] == b"\x7fELF")
        check("从 libaria2.deb 提取 libaria2.so.0.0.0 成功", bool(lib_so))
        check("libaria2.so 为 ELF 共享库", bool(lib_so) and lib_so[:4] == b"\x7fELF")

        # 4) _install_from_deb（monkeypatch _download，避免联网）
        orig_download = ab._download

        def fake_download(url, timeout=90.0):
            return l_bytes if "libaria2" in url else a_bytes

        ab._download = fake_download
        try:
            dest = tempfile.mkdtemp(prefix="lh_aria2_")
            bin_path, lib_dir = ab._install_from_deb(dest)
            check("_install_from_deb 返回 aria2c 路径", os.path.basename(bin_path) == "aria2c")
            check("aria2c 落地且非空", os.path.getsize(bin_path) == len(aria_bin))
            check("aria2c 具备可执行位（POSIX）", os.name == "nt" or os.access(bin_path, os.X_OK))
            check("libaria2.so.0 落地到 lib 子目录", os.path.isdir(lib_dir) and os.path.isfile(os.path.join(lib_dir, "libaria2.so.0")))
            check("libaria2.so.0 内容与提取一致", open(os.path.join(lib_dir, "libaria2.so.0"), "rb").read() == lib_so)

            # 已缓存时 ensure_aria2_linux 不重复下载（当前平台非 Linux，直接返回 None, None）
            if os.name == "nt":
                p, how = ab.ensure_aria2_linux(dest)
                check("Windows 下 ensure_aria2_linux 直接返回 (None, None)", p is None and how is None)
        finally:
            ab._download = orig_download

        # 4b) _install_extra_lib：用本地 libssh2.deb 夹具补齐 libssh2.so.1
        ssh2_deb = os.path.join(fixtures, "libssh2.deb")
        if os.path.isfile(ssh2_deb):
            with open(ssh2_deb, "rb") as f:
                s_bytes = f.read()
            orig_download2 = ab._download
            ab._download = lambda url, timeout=90.0: s_bytes
            try:
                d2 = tempfile.mkdtemp(prefix="lh_aria2_extra_")
                os.makedirs(os.path.join(d2, "lib"), exist_ok=True)
                ok_extra = ab._install_extra_lib("libssh2.so.1", os.path.join(d2, "lib"))
                check("_install_extra_lib 补齐 libssh2.so.1", ok_extra and os.path.isfile(os.path.join(d2, "lib", "libssh2.so.1")))
                check("libssh2.so.1 为 ELF 共享库", open(os.path.join(d2, "lib", "libssh2.so.1"), "rb").read()[:4] == b"\x7fELF")
                check("未知 soname 返回 False", ab._install_extra_lib("libnope.so.9", os.path.join(d2, "lib")) is False)
            finally:
                ab._download = orig_download2
        else:
            print("  [SKIP] 未找到 data/tmp_aria2/libssh2.deb，跳过依赖补齐用例")

    # 5) apply_linux_bootstrap 在 Windows 下应透传 config.ARIA2C_PATH 不改动
    from app import config
    before = config.ARIA2C_PATH
    got = ab.apply_linux_bootstrap()
    check("Windows 下 apply_linux_bootstrap 透传现有 ARIA2C_PATH", got == before)

    # 6) diagnose 只读诊断结构
    d = ab.diagnose()
    check("diagnose 返回平台与架构", d.get("platform") is not None and d.get("machine") is not None)
    check("diagnose 含候选路径与 last_result", "aria2c_path" in d and isinstance(d.get("last_result"), dict))
    check("Windows 下 diagnose 不做镜像探测", "mirror_probe" not in d)

    # 7) selftest（Windows 下 ensure 返回 None，结果为 ok=False，不报错）
    st = ab.selftest()
    check("selftest 返回结构含 ok/result", isinstance(st, dict) and "ok" in st and "last_result" in st)
    check("Windows 下 selftest ok=False（不伪造成功）", st.get("ok") is False)

    print(f"\n== aria2 bootstrap 测试：{PASS} 通过 / {FAIL} 失败 ==")
    for x in FAILURES:
        print("  FAILED:", x)
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
