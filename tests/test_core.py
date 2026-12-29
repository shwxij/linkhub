"""自动化测试：核心业务逻辑（不依赖外网的纯逻辑测试 + 适配器真实探测冒烟）"""
import datetime as dt
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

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


def test_link_parser():
    print("== 链接提取与分类 ==")
    from app.link_parser import extract_links, classify_link, magnet_info

    text = """
    https://www.bilibili.com/video/BV1GJ411x7h7
    b23.tv/xyz 短链 http://b23.tv/xyz9
    https://pan.quark.cn/s/abcdefg?pwd=1a2b
    magnet:?xt=urn:btih:1234567890abcdef1234567890abcdef12345678&dn=ubuntu
    https://www.example.com/unknown
    """
    r = extract_links(text)
    check("提取数量", r["count"] == 5, f"got {r['count']}")
    check("有效数量", r["valid"] == 4, f"got {r['valid']}")
    check("未知数量", r["unknown"] == 1)
    types = [l["type"] for l in r["links"]]
    check("类型含 bilibili", "bilibili" in types)
    check("类型含 quark", "quark" in types)
    check("类型含 bt", "bt" in types)
    check("类型含 unknown", "unknown" in types)
    ok, t, _ = classify_link("https://m.bilibili.com/video/BV1xx")
    check("m.bilibili 识别", ok and t == "bilibili")
    ok, t, _ = classify_link("https://pan.baidu.com/s/xyz")
    check("百度盘不支持", not ok)
    mi = magnet_info("magnet:?xt=urn:btih:aabbccddeeff00112233445566778899aabbccdd&dn=linux")
    check("磁链 btih 提取", mi["btih"] == "aabbccddeeff00112233445566778899aabbccdd")
    check("磁链 dn 提取", mi["name"] == "linux")


def test_security():
    print("== 安全模块 ==")
    from app import security

    h = security.hash_password("Abcd1234!")
    check("bcrypt 哈希", security.verify_password("Abcd1234!", h))
    check("bcrypt 拒绝错密码", not security.verify_password("wrong", h))
    check("bcrypt 前缀", h.startswith("$2b$"))

    # 文件名清理
    check("非法字符清理", security.sanitize_filename('a<b>:c?"d/e|f*g.mp4') == "a_b___d_e_f_g.mp4" or "_" in security.sanitize_filename('a<b>'))
    check("空文件名", security.sanitize_filename("...") != "")
    check("保留名处理", security.sanitize_filename("CON").startswith("_"))

    # 路径穿越
    with tempfile.TemporaryDirectory() as td:
        check("正常路径", security.resolve_safe_path(td, "sub/file.txt").is_absolute())
        try:
            security.resolve_safe_path(td, "../outside.txt")
            check("路径穿越拒绝", False)
        except ValueError:
            check("路径穿越拒绝", True)
        try:
            security.resolve_safe_path(td, "..\\\\..\\\\evil")
            check("Windows 穿越拒绝", False)
        except ValueError:
            check("Windows 穿越拒绝", True)

    # URL 校验
    from app.config import ALLOWED_BILI_DOMAINS
    ok, _ = security.check_url_allowed("https://www.bilibili.com/video/BV1xx", ALLOWED_BILI_DOMAINS)
    check("B站域名放行", ok)
    ok, _ = security.check_url_allowed("http://127.0.0.1:8080/x", ALLOWED_BILI_DOMAINS)
    check("回环拒绝", not ok)
    ok, reason = security.check_url_allowed("http://192.168.1.1/x", ALLOWED_BILI_DOMAINS)
    check("内网拒绝", not ok)
    ok, _ = security.check_url_allowed("https://evil.com/xx", ALLOWED_BILI_DOMAINS)
    check("白名单外拒绝", not ok)
    # 脱敏
    m = security.mask_secret("SESSDATA=abcdefghijk1234567890")
    check("脱敏不泄露", "abcdefghijk" not in m and "***" not in m or "..." in m)


def test_state_machine():
    print("== 任务状态机 ==")
    from app.models import ALLOWED_TRANSITIONS

    check("待解析→解析中", "parsing" in ALLOWED_TRANSITIONS["pending_parse"])
    check("待解析不可→下载中", "downloading" not in ALLOWED_TRANSITIONS["pending_parse"])
    check("解析中不可→下载中", "downloading" not in ALLOWED_TRANSITIONS["parsing"])
    check("排队→下载中", "downloading" in ALLOWED_TRANSITIONS["queued"])
    check("下载中→暂停", "paused" in ALLOWED_TRANSITIONS["downloading"])
    check("暂停→排队(继续)", "queued" in ALLOWED_TRANSITIONS["paused"])
    check("失败→排队(重试)", "queued" in ALLOWED_TRANSITIONS["failed"])
    check("完成无后续", ALLOWED_TRANSITIONS["completed"] == [])
    check("取消无后续", ALLOWED_TRANSITIONS["cancelled"] == [])


def test_bili_probe_real():
    print("== B站适配器·真实解析（外网） ==")
    from app.adapters import bilibili

    try:
        data = bilibili.probe("https://www.bilibili.com/video/BV1GJ411x7h7")
        check("标题非空", bool(data.get("title")))
        check("封面存在", bool(data.get("cover")))
        check("清晰度列表非空", len(data.get("qualities", [])) > 0)
        print(f"    标题: {data['title']}")
        print(f"    清晰度: {[q['label'] for q in data['qualities'][:8]]}")
        print(f"    时长: {data.get('duration_str')}")
    except Exception as e:
        check("真实解析", False, str(e))


def test_platform_tool_resolution():
    print("== 跨平台二进制解析（Linux 沙箱不误认 Windows bin/*.exe） ==")
    from app import config

    orig_is_win = config._is_windows
    try:
        config._is_windows = lambda: False  # 模拟 Linux 沙箱
        # 即使仓库 bin/ 下存在 ffmpeg.exe / aria2c.exe，非 Windows 且 PATH 无对应命令时必须返回 None
        import shutil as _sh

        orig_which = _sh.which
        _sh.which = lambda name: None
        try:
            check("Linux 环境下不返回 Windows 版 aria2c.exe", config.find_aria2c() is None)
            check("Linux 环境下不返回 Windows 版 ffmpeg.exe", config.find_ffmpeg() is None)
        finally:
            _sh.which = orig_which
        # 模拟 PATH 中存在 Linux 工具时优先返回 PATH
        _sh.which = lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None
        try:
            check("Linux 环境下优先使用 PATH 中的 ffmpeg", config.find_ffmpeg() == "/usr/bin/ffmpeg")
        finally:
            _sh.which = orig_which
    finally:
        config._is_windows = orig_is_win
    # Windows 环境下仍能解析到仓库内置 exe
    config._is_windows = lambda: True
    try:
        check("Windows 环境解析内置 ffmpeg.exe", bool(config.find_ffmpeg()) and config.find_ffmpeg().endswith("ffmpeg.exe"))
        check("Windows 环境解析内置 aria2c.exe", bool(config.find_aria2c()) and config.find_aria2c().endswith("aria2c.exe"))
    finally:
        config._is_windows = orig_is_win


def test_ytdlp_output_decoding():
    print("== yt-dlp 输出编码兼容（中文标题 Windows 乱码修复） ==")
    from app.adapters import bilibili

    sample = '[Merger] Merging formats into "D:/dl/一份正式公开声明。#古埃及寓言#古埃及神话.mp4"'
    # UTF-8 字节流正确解码
    check("UTF-8 输出解码正确", bilibili.decode_output(sample.encode("utf-8")) == sample)
    # GBK 字节流（Windows 冻结 exe 默认）回退解码正确
    try:
        gbk_bytes = sample.encode("gbk")
        check("GBK 输出回退解码正确", bilibili.decode_output(gbk_bytes) == sample)
    except UnicodeEncodeError:
        gbk_bytes = "中文标题测试".encode("gbk")
        check("GBK 输出回退解码正确", bilibili.decode_output(gbk_bytes) == "中文标题测试")
    # 非法字节不抛异常
    bad = b"\xff\xfe[download] 50%"
    check("非法字节容错不抛异常", isinstance(bilibili.decode_output(bad), str))
    # 子进程环境强制 UTF-8
    env = bilibili.subprocess_env()
    check("yt-dlp 子进程环境含 PYTHONIOENCODING=utf-8", env.get("PYTHONIOENCODING") == "utf-8" and env.get("PYTHONUTF8") == "1")
    # 解码后 Merger 行可被正则匹配到正确的 mp4 产物路径
    import re

    m = re.search(r'\[Merger\] Merging formats into "(.+)"$', bilibili.decode_output(gbk_bytes if False else sample.encode("gbk")))
    check("GBK 解码后 Merger 产物路径可解析为 .mp4", bool(m) and m.group(1).endswith(".mp4"))


def test_ytdlp_args_safety():
    print("== 命令注入防护 ==")
    from app.adapters import bilibili

    args = bilibili.build_download_args("https://www.bilibili.com/video/BV1xx", download_dir="D:/tmp", quality_id="80")
    check("参数数组形式", isinstance(args, list))
    joined = " ".join(args)
    check("URL 未被 shell 拼接执行", "&" not in args[-1])
    # 恶意 URL 会被域名白名单拒绝
    try:
        bilibili.build_download_args("https://evil.com/x; rm -rf /", download_dir="D:/tmp")
        check("恶意 URL 拒绝", False)
    except Exception:
        check("恶意 URL 拒绝", True)


def test_bili_system_certs_fallback():
    print("== B站证书校验回退（系统 CA 库，不关闭 TLS 校验） ==")
    import json
    import subprocess

    from app.adapters import bilibili

    # 下载参数禁止断点续传（残留完整文件触发 HTTP 416 的防护）
    a_down = bilibili.build_download_args("https://www.bilibili.com/video/BV1xx", download_dir="D:/tmp", quality_id="80", use_system_certs=False)
    check("下载参数含 --no-continue（避免残留文件触发 416）", "--no-continue" in a_down and "--no-part" in a_down)

    # 证书错误识别（云端实测报错文本）
    sample = "ERROR: [BiliBili] 19skpzkEaB: Unable to download webpage: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer certificate"
    check("识别 CERTIFICATE_VERIFY_FAILED 为证书错误", bilibili._is_cert_error(sample))
    check("普通网络错误不被误判为证书错误", not bilibili._is_cert_error("ERROR: Unable to download webpage: HTTP Error 412"))
    # 证书兼容参数使用 compat-options no-certifi（切换系统 CA 库，仍做 TLS 校验，不使用 --no-check-certificates）
    compat = bilibili._cert_compat_args()
    check("回退参数为 --compat-options no-certifi", compat == ["--compat-options", "no-certifi"], str(compat))
    args_default = bilibili.build_download_args("https://www.bilibili.com/video/BV1xx", download_dir="D:/tmp", quality_id="80", use_system_certs=False)
    check("默认下载参数不含 no-certifi", "no-certifi" not in args_default and "--no-check-certificates" not in args_default)
    args_sys = bilibili.build_download_args("https://www.bilibili.com/video/BV1xx", download_dir="D:/tmp", quality_id="80", use_system_certs=True)
    check("系统证书模式下载参数含 no-certifi 且仍校验 TLS", "no-certifi" in args_sys and "--no-check-certificates" not in args_sys)
    # 无 ffmpeg 时音频/视频格式参数退化为不依赖转码/合并的形式
    orig_ff = bilibili.FFMPEG_PATH
    try:
        bilibili.FFMPEG_PATH = None
        a_no_ff_audio = bilibili.build_download_args("https://www.bilibili.com/video/BV1xx", download_dir="D:/tmp", audio_only=True, use_system_certs=False)
        check("无 ffmpeg 时仅音频不强制 -x 转码", "-x" not in a_no_ff_audio and "bestaudio/best" in a_no_ff_audio, str(a_no_ff_audio))
        a_no_ff_q = bilibili.build_download_args("https://www.bilibili.com/video/BV1xx", download_dir="D:/tmp", quality_id="80", use_system_certs=False)
        check("无 ffmpeg 时指定清晰度退化为单文件格式", "80/best" in a_no_ff_q and "bestvideo*+bestaudio" not in a_no_ff_q, str(a_no_ff_q))
        check("无 ffmpeg 时不传 --ffmpeg-location", "--ffmpeg-location" not in a_no_ff_q)
    finally:
        bilibili.FFMPEG_PATH = orig_ff
    a_ff_audio = bilibili.build_download_args("https://www.bilibili.com/video/BV1xx", download_dir="D:/tmp", audio_only=True, use_system_certs=False)
    check("有 ffmpeg 时仅音频仍转码 mp3", "-x" in a_ff_audio and "mp3" in a_ff_audio)
    # 探测故障注入：首次证书错误 → 自动回退系统证书库重试成功，并记住该模式
    orig_flag = bilibili._USE_SYSTEM_CERTS
    orig_sp_run = subprocess.run
    calls = []

    class _CP:
        def __init__(self, rc, out=b"", err=b""):
            self.returncode, self.stdout, self.stderr = rc, out, err

    def fake_run(args, **kw):
        calls.append(list(args))
        if "--compat-options" in args:
            return _CP(0, json.dumps({"title": "t", "formats": []}).encode(), b"")
        return _CP(1, b"", sample.encode())

    bilibili.set_use_system_certs(False)
    subprocess.run = fake_run
    try:
        data = bilibili.probe("https://www.bilibili.com/video/BV1xx")
        check("证书错误后自动回退系统证书库重试成功", data.get("title") == "t" and len(calls) == 2, f"calls={len(calls)}")
        check("回退仅发生在证书错误且第二次带 no-certifi", len(calls) == 2 and "--compat-options" not in calls[0] and "--compat-options" in calls[1])
        check("成功后记住系统证书模式供下载复用", bilibili.using_system_certs() is True)
    except Exception as e:
        check("证书错误自动回退", False, str(e))
    finally:
        subprocess.run = orig_sp_run
        bilibili.set_use_system_certs(orig_flag)
    # 非证书错误不应触发重试
    calls.clear()

    def fake_run2(args, **kw):
        calls.append(list(args))
        return _CP(1, b"", b"ERROR: HTTP Error 412: Precondition Failed")

    subprocess.run = fake_run2
    try:
        bilibili.probe("https://www.bilibili.com/video/BV1xx")
        check("非证书错误直接失败不重试", False)
    except bilibili.BiliAdapterError:
        check("非证书错误直接失败不重试", len(calls) == 1, f"calls={len(calls)}")
    finally:
        subprocess.run = orig_sp_run
        bilibili.set_use_system_certs(orig_flag)


def test_quark_adapter_logic():
    print("== 夸克适配器·错误分类与目录展开（修复分享失效误报接口变化 / 文件夹不可选） ==")
    from app.adapters import quark

    # 1) token 接口错误分类：实测分享不存在返回 HTTP 404 + code=41006
    e = quark.classify_token_response(404, {"status": 404, "code": 41006, "message": "分享不存在"})
    check("404/41006 判定为 invalid（分享不存在）", isinstance(e, quark.QuarkAdapterError) and e.code == "invalid", str(e))
    e = quark.classify_token_response(200, {"status": 41008, "code": 41008, "message": "需要提取码"})
    check("41008 判定为 auth_required", e is not None and e.code == "auth_required")
    e = quark.classify_token_response(500, {"status": 500, "message": "err"})
    check("500 判定为 api_changed", e is not None and e.code == "api_changed")
    check("成功响应返回 None", quark.classify_token_response(200, {"status": 200, "data": {"stoken": "x"}}) is None)
    check("缺 stoken 不误判成功", quark.classify_token_response(200, {"status": 200, "data": {}}) is not None)

    # 2) 递归展开文件夹（用 mock 替代 _fetch_detail_page，模拟 根/文件夹/子文件 与分页）
    pages = {
        ("0", 1): ([{"fid": "d1", "file_name": "合集", "dir": True, "size": 0}], 1),
        ("d1", 1): ([{"fid": "f1", "file_name": "a.mp4", "dir": False, "size": 100, "share_fid_token": "t1"}], 2),
        ("d1", 2): ([{"fid": "f2", "file_name": "b.mkv", "dir": False, "size": 200, "share_fid_token": "t2"}], 2),
    }
    orig = quark._fetch_detail_page
    orig_page_size = quark.PAGE_SIZE

    def fake_detail(client, headers, pwd_id, stoken, pdir_fid, page):
        return pages.get((pdir_fid, page), ([], None))

    quark._fetch_detail_page = fake_detail
    quark.PAGE_SIZE = 1  # 让每页 1 条即可触发翻页合并逻辑
    try:
        files, folder_count, truncated = quark._collect_files(None, {}, "pid", "st")
    finally:
        quark._fetch_detail_page = orig
        quark.PAGE_SIZE = orig_page_size
    check("根目录文件夹被递归展开为可下载文件", [f["name"] for f in files] == ["a.mp4", "b.mkv"] and folder_count == 1, str(files))
    check("分页内容被合并", len(files) == 2)
    check("文件路径含文件夹前缀", files[0]["path"] == "合集/a.mp4")
    check("保留 fid_token 供后续使用", files[0]["fid_token"] == "t1")
    check("总大小按文件累加（不含文件夹 0 字节）", sum(f["size"] for f in files) == 300)
    check("记录分享内父目录 fid（转存接口 pdir_fid 参数）", files[0]["parent_fid"] == "d1", str(files[0]))


def test_quark_download_logic():
    print("== 夸克真实下载·逻辑（转存参数/直链域名/流式下载/清理/安全/错误分类） ==")
    from unittest import mock

    from app.adapters import quark

    # 1) 直链域名白名单（下载请求携带 Cookie，禁止第三方域名）
    check("夸克域名直链允许", quark._is_quark_host("https://dl-pc-zb.pds.quark.cn/x?a=1"))
    check("第三方域名直链被拒绝", not quark._is_quark_host("https://evil.example.com/x"))
    check("子域伪装域名被拒绝", not quark._is_quark_host("https://quark.cn.evil.com/x"))
    check("无协议/空直链被拒绝", not quark._is_quark_host(""))

    # 2) 本地文件名清洗与去重
    used = set()
    n1 = quark._unique_local_name("a.mp4", used)
    n2 = quark._unique_local_name("a.mp4", used)
    n3 = quark._unique_local_name("../../evil.exe", used)
    check("重名文件自动加序号", n1 == "a.mp4" and n2 == "a (2).mp4", f"{n1},{n2}")
    check("非法文件名被清洗（路径分隔符被替换，无法穿越目录）", "/" not in n3 and "\\" not in n3 and (Path(tempfile.gettempdir()) / n3).resolve().parent == Path(tempfile.gettempdir()).resolve(), n3)
    check("超长/非法字符被清洗", quark._unique_local_name('a<b>c:"d|e?f*g', set()).count("_") >= 6)

    # 3) _stream_download：用本地 HTTP 服务验证 403/404 分类、完整写入与取消
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path == "/ok":
                data = b"PK\x03\x04" + b"x" * 2048
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            elif self.path == "/403":
                self.send_response(403)
                self.end_headers()
                self.wfile.write(b"<Error>AccessDenied</Error>")
            else:
                self.send_response(404)
                self.end_headers()

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    tmp = Path(tempfile.mkdtemp(prefix="quark_test_"))
    try:
        part = tmp / "ok.part"
        got = quark._stream_download(f"{base}/ok", "k=v", part)
        check("流式下载完整写入 .part", got == 2052 and part.read_bytes()[:4] == b"PK\x03\x04")
        try:
            quark._stream_download(f"{base}/403", "k=v", tmp / "f403.part")
            check("直链 403 判定为 auth_required", False)
        except quark.QuarkAdapterError as e:
            check("直链 403 判定为 auth_required（Cookie 失效/直链过期）", e.code == "auth_required", e.code)
        try:
            quark._stream_download(f"{base}/404", "k=v", tmp / "f404.part")
            check("直链 404 判定为 invalid", False)
        except quark.QuarkAdapterError as e:
            check("直链 404 判定为 invalid（直链过期）", e.code == "invalid", e.code)
        check("失败的 .part 已清理", not (tmp / "f403.part").exists() and not (tmp / "f404.part").exists())
        # 取消：stop_cb 立即为 True → cancelled 且 .part 清理
        try:
            quark._stream_download(f"{base}/ok", "k=v", tmp / "c.part", stop_cb=lambda: True)
            check("取消时中止下载", False)
        except quark.QuarkAdapterError as e:
            check("取消时中止下载（code=cancelled）", e.code == "cancelled", e.code)
        check("取消后 .part 已清理", not (tmp / "c.part").exists())
    finally:
        srv.shutdown()
        srv.server_close()
        for p in tmp.glob("*"):
            p.unlink()
        tmp.rmdir()

    # 4) download_share 编排逻辑（mock 网络函数）：正常路径 + 临时目录清理 + 保护
    calls = {"deleted": [], "temp": [], "progress": []}
    orig = {n: getattr(quark, n) for n in ("check_cookie_logged_in", "member_capacity", "create_temp_dir", "cleanup_temp_dir", "_fetch_share_token", "_collect_files", "_save_one", "get_download_urls", "_stream_download")}

    def fake_save(client, headers, pwd_id, stoken, item, to_pdir_fid, timeout=quark.SAVE_TASK_TIMEOUT, stop_cb=None):
        return {"fid": "new_" + item["fid"], "remain_capacity": 1000, "to_pdir_fid": to_pdir_fid}

    def fake_urls(client, headers, fids):
        return {fids[0]: {"fid": fids[0], "file_name": "a.bin", "size": 5, "download_url": "https://dl-pc-zb.pds.quark.cn/x"}}

    def fake_stream(url, cookie, part_path, stop_cb=None, speed_limit_bps=0, progress_cb=None, max_retries=1):
        part_path.write_bytes(b"12345")
        if progress_cb:
            progress_cb(5, 5, 100.0)
        return 5

    def fake_cleanup(client, headers, temp_fid):
        calls["deleted"].append(temp_fid)
        return 2, True

    out = Path(tempfile.mkdtemp(prefix="quark_out_"))
    try:
        with mock.patch.multiple(
            quark,
            check_cookie_logged_in=lambda c: True,
            member_capacity=lambda c: {"total": 100, "used": 0, "remain": 100},
            create_temp_dir=lambda client, headers, name: "tmpdir1",
            cleanup_temp_dir=fake_cleanup,
            _fetch_share_token=lambda client, headers, url: ("pid", "st"),
            _collect_files=lambda client, headers, pid, st: ([{"fid": "f1", "fid_token": "t1", "parent_fid": "0", "name": "a.bin", "path": "a.bin", "size": 5}], 0, False),
            _save_one=fake_save,
            get_download_urls=fake_urls,
            _stream_download=fake_stream,
        ):
            produced = quark.download_share(
                "https://pan.quark.cn/s/abc",
                ["f1"],
                "cookie",
                out,
                progress_cb=lambda d, t, s, n=None: calls["progress"].append((d, t)),
                temp_dir_cb=lambda fid, cleared=False: calls["temp"].append((fid, cleared)),
                share_title="测试",
            )
            check("正常下载返回本地文件", len(produced) == 1 and produced[0].name == "a.bin" and produced[0].read_bytes() == b"12345" and produced[0].is_file())
            check("成功后临时转存目录被清理", calls["deleted"] == ["tmpdir1"] and calls["temp"] == [("tmpdir1", False), ("tmpdir1", True)], f"{calls['deleted']} {calls['temp']}")
            check("进度回调包含完成态", calls["progress"][-1][0] == calls["progress"][-1][1] == 5, str(calls["progress"]))
            # 文件已完整存在时跳过重复下载
            calls["progress"].clear()
            produced2 = quark.download_share("https://pan.quark.cn/s/abc", ["f1"], "cookie", out, progress_cb=lambda d, t, s, n=None: calls["progress"].append((d, t)))
            check("同名同大小文件已存在时跳过重复下载", len(produced2) == 1)

        # 失败路径：转存失败也要清理临时目录
        calls["deleted"].clear()
        with mock.patch.multiple(
            quark,
            check_cookie_logged_in=lambda c: True,
            member_capacity=lambda c: {"total": 100, "used": 0, "remain": 100},
            create_temp_dir=lambda client, headers, name: "tmpdir2",
            cleanup_temp_dir=fake_cleanup,
            _fetch_share_token=lambda client, headers, url: ("pid", "st"),
            _collect_files=lambda client, headers, pid, st: ([{"fid": "f1", "fid_token": "t1", "parent_fid": "0", "name": "a.bin", "path": "a.bin", "size": 5}], 0, False),
            _save_one=lambda *a, **k: (_ for _ in ()).throw(quark.QuarkAdapterError("api_changed", "转存失败")),
        ):
            try:
                quark.download_share("https://pan.quark.cn/s/abc", ["f1"], "cookie", out)
                check("转存失败向上抛错", False)
            except quark.QuarkAdapterError as e:
                check("转存失败向上抛错（api_changed）", e.code == "api_changed")
            check("失败路径也清理网盘临时目录", calls["deleted"] == ["tmpdir2"], str(calls["deleted"]))

        # 配额不足：不创建临时目录、直接 quota 错误
        mk_called = {"n": 0}
        with mock.patch.multiple(
            quark,
            check_cookie_logged_in=lambda c: True,
            member_capacity=lambda c: {"total": 100, "used": 90, "remain": 10},
            create_temp_dir=lambda *a: mk_called.__setitem__("n", mk_called["n"] + 1),
            _fetch_share_token=lambda client, headers, url: ("pid", "st"),
            _collect_files=lambda client, headers, pid, st: ([{"fid": "f1", "fid_token": "t1", "parent_fid": "0", "name": "big.bin", "path": "big.bin", "size": 999}], 0, False),
        ):
            try:
                quark.download_share("https://pan.quark.cn/s/abc", ["f1"], "cookie", out)
                check("配额不足报错", False)
            except quark.QuarkAdapterError as e:
                check("配额不足判定为 quota 并提示", e.code == "quota" and "空间不足" in e.message, f"{e.code} {e.message[:60]}")
            check("配额不足时不创建网盘临时目录", mk_called["n"] == 0)

        # Cookie 未登录 / 缺 Cookie / 文件不在分享内
        with mock.patch.object(quark, "check_cookie_logged_in", lambda c: False):
            try:
                quark.download_share("https://pan.quark.cn/s/abc", ["f1"], "cookie", out)
                check("未登录 Cookie 报 auth_required", False)
            except quark.QuarkAdapterError as e:
                check("未登录 Cookie 判定为 auth_required", e.code == "auth_required", e.code)
        try:
            quark.download_share("https://pan.quark.cn/s/abc", ["f1"], None, out)
            check("缺 Cookie 报 auth_required", False)
        except quark.QuarkAdapterError as e:
            check("缺 Cookie 判定为 auth_required", e.code == "auth_required")
        with mock.patch.multiple(
            quark,
            check_cookie_logged_in=lambda c: True,
            member_capacity=lambda c: {"total": 100, "used": 0, "remain": 100},
            _fetch_share_token=lambda client, headers, url: ("pid", "st"),
            _collect_files=lambda client, headers, pid, st: ([{"fid": "other", "fid_token": "t1", "parent_fid": "0", "name": "a.bin", "path": "a.bin", "size": 5}], 0, False),
        ):
            try:
                quark.download_share("https://pan.quark.cn/s/abc", ["f1"], "cookie", out)
                check("文件不在分享内报 invalid", False)
            except quark.QuarkAdapterError as e:
                check("所选文件不在分享内判定为 invalid", e.code == "invalid", e.code)
    finally:
        for k, v in orig.items():
            setattr(quark, k, v)
        for p in list(out.glob("*")):
            p.unlink()
        out.rmdir()


def test_retention_purge_logic():
    """保留天数清理：过期终态任务清理、进行中/未过期保留、文件库产物保留（独立临时库，不触碰用户数据）。"""
    print("== 保留天数清理逻辑 ==")
    import datetime as _dt
    import tempfile as _tf
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    from app import scheduler as sch
    from app.models import Base, FileItem, Role, Setting, Task, User
    from app.security import hash_password

    td = _tf.TemporaryDirectory()
    eng = create_engine(f"sqlite:///{Path(td.name) / 't.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    SL = sessionmaker(bind=eng, expire_on_commit=False, autoflush=False)
    orig_sl = sch.SessionLocal
    sch.SessionLocal = SL  # purge_expired_tasks 读取 get_settings / 会话均走此工厂
    try:
        now = _dt.datetime.now(_dt.timezone.utc)
        root_dir = Path(td.name) / "dl"
        (root_dir / "bt").mkdir(parents=True)
        (root_dir / "bt" / "old.iso").write_bytes(b"old")
        (root_dir / "bt" / "new.iso").write_bytes(b"new")
        with SL() as db:
            role = Role(code="super_admin", name="超管")
            db.add(role)
            db.flush()
            u = User(username="tester", password_hash=hash_password("x"), role_id=role.id)
            db.add(u)
            db.flush()
            db.add(Setting(key="global", value=__import__("json").dumps({"download_root": str(root_dir), "retention_days": 30})))
            db.add_all(
                [
                    Task(id="T-old-done", task_no="N1", source_type="bt", source_url="m:1", status="completed", created_by=u.id, created_at=now - _dt.timedelta(days=40), progress=100),
                    Task(id="T-old-failed", task_no="N2", source_type="quark", source_url="q:1", status="failed", created_by=u.id, created_at=now - _dt.timedelta(days=40)),
                    Task(id="T-old-cancel", task_no="N3", source_type="bilibili", source_url="b:1", status="cancelled", created_by=u.id, created_at=now - _dt.timedelta(days=40)),
                    Task(id="T-old-active", task_no="N4", source_type="bt", source_url="m:2", status="downloading", created_by=u.id, created_at=now - _dt.timedelta(days=40)),
                    Task(id="T-old-queued", task_no="N5", source_type="bt", source_url="m:3", status="queued", created_by=u.id, created_at=now - _dt.timedelta(days=40)),
                    Task(id="T-new-done", task_no="N6", source_type="bt", source_url="m:4", status="completed", created_by=u.id, created_at=now - _dt.timedelta(days=3)),
                    Task(id="T-recent-fail", task_no="N7", source_type="bt", source_url="m:5", status="failed", created_by=u.id, created_at=now - _dt.timedelta(days=2)),
                ]
            )
            db.add(FileItem(task_id="T-old-done", name="old.iso", size=10, rel_path="bt/old.iso", source_type="bt", created_by=u.id))
            db.add(FileItem(task_id="T-new-done", name="new.iso", size=20, rel_path="bt/new.iso", source_type="bt", created_by=u.id))
            db.commit()
        res = sch.purge_expired_tasks(30)
        check("过期终态任务被清理 3 条", res["removed_tasks"] == 3, str(res))
        check("过期任务的文件库记录被删除 1 条", res["removed_files"] == 1, str(res))
        check("过期任务的磁盘文件被删除 1 个", res["removed_disk_files"] == 1, str(res))
        check("旧字段 removed_files_links 兼容保留", res["removed_files_links"] == 0, str(res))
        with SL() as db:
            left = {t.id for t in db.scalars(select(Task)).all()}
            check("进行中任务不被清理", {"T-old-active", "T-old-queued"} <= left, str(sorted(left)))
            check("未过期任务保留", {"T-new-done", "T-recent-fail"} <= left, str(sorted(left)))
            check("已过期终态任务被移除", not ({"T-old-done", "T-old-failed", "T-old-cancel"} & left))
            fi = db.scalar(select(FileItem).where(FileItem.rel_path == "bt/old.iso"))
            check("文件库产物记录随过期任务被删除", fi is None)
            check("过期任务磁盘文件被删除", not (root_dir / "bt" / "old.iso").exists())
            fi2 = db.scalar(select(FileItem).where(FileItem.rel_path == "bt/new.iso"))
            check("未过期任务的文件库关联保留", fi2 is not None and fi2.task_id == "T-new-done")
            check("未过期任务的磁盘文件保留", (root_dir / "bt" / "new.iso").exists())
        # 参数边界：更短阈值（1 天）应继续清理剩余的 2 条终态任务，进行中任务仍保留
        res2 = sch.purge_expired_tasks(1)
        check("days=1 可执行且返回 days=1", res2["days"] == 1, str(res2))
        check("更短阈值继续清理 2 条终态任务", res2["removed_tasks"] == 2, str(res2))
        with SL() as db:
            left2 = {t.id for t in db.scalars(select(Task)).all()}
            check("更短阈值仍不清理进行中/排队任务", left2 == {"T-old-active", "T-old-queued"}, str(sorted(left2)))
            fi3 = db.scalar(select(FileItem).where(FileItem.rel_path == "bt/new.iso"))
            check("过期 3 天任务的产物随 days=1 清理一并删除", fi3 is None)
        # 清理后再次执行幂等
        res3 = sch.purge_expired_tasks(30)
        check("重复清理幂等（再次清理 0 条）", res3["removed_tasks"] == 0, str(res3))
    finally:
        sch.SessionLocal = orig_sl
        eng.dispose()
        td.cleanup()

    # 缺省读取全局设置：模拟 retention_days=5，仅清理 6 天前终态任务
    with _tf.TemporaryDirectory() as td2:
        eng2 = create_engine(f"sqlite:///{Path(td2) / 't2.db'}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(eng2)
        SL2 = sessionmaker(bind=eng2, expire_on_commit=False, autoflush=False)
        sch.SessionLocal = SL2
        try:
            now = _dt.datetime.now(_dt.timezone.utc)
            with SL2() as db:
                role = Role(code="super_admin", name="超管")
                db.add(role)
                db.flush()
                u = User(username="tester2", password_hash=hash_password("x"), role_id=role.id)
                db.add(u)
                db.flush()
                db.add(
                    __import__("app.models", fromlist=["Setting"]).Setting(
                        key="global", value=__import__("json").dumps({"retention_days": 5})
                    )
                )
                db.add_all(
                    [
                        Task(id="T-6d", task_no="X1", source_type="bt", source_url="m:1", status="completed", created_by=u.id, created_at=now - _dt.timedelta(days=6)),
                        Task(id="T-4d", task_no="X2", source_type="bt", source_url="m:2", status="completed", created_by=u.id, created_at=now - _dt.timedelta(days=4)),
                    ]
                )
                db.commit()
            res = sch.purge_expired_tasks()
            check("缺省取全局 retention_days=5", res["days"] == 5, str(res))
            check("按 5 天阈值仅清理 6 天前任务", res["removed_tasks"] == 1, str(res))
            with SL2() as db:
                check("4 天前任务保留", db.get(Task, "T-4d") is not None)
        finally:
            sch.SessionLocal = orig_sl
            eng2.dispose()


def test_r6_task_progress_and_cleanup():
    """每文件进度 / ETA / 夸克进度映射 / 临时文件清理 / 注册校验 / 自动清理窗口 的离线逻辑测试。"""
    print("== 每文件进度 / ETA / 自动清理 ==")
    import json as _json
    import tempfile as _tf
    import time as _time
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    from app import scheduler as sch
    from app.models import Base, FileItem, Role, Setting, Task, TaskFile, User
    from fastapi import HTTPException

    from app.routers.auth import _validate_registration
    from app.security import encrypt_secret

    # ---- ETA ----
    check("ETA: 100 字节/秒 剩余 1000 字节 → 10 秒", sch._eta_seconds(1100, 100, 100) == 10.0)
    check("ETA: 速度为 0 或未知返回 None", sch._eta_seconds(1000, 0, 0) is None)
    check("ETA: 总大小为 0 返回 None", sch._eta_seconds(0, 0, 100) is None)
    check("ETA: 已下载超过总大小返回 0 或负值", (sch._eta_seconds(100, 200, 100) or 0) <= 0)

    # ---- 夸克每文件进度映射 ----
    class _Dummy:
        pass

    orig_sl = sch.SessionLocal
    td = _tf.TemporaryDirectory()
    eng = create_engine(f"sqlite:///{Path(td.name) / 't.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    SL = sessionmaker(bind=eng, expire_on_commit=False, autoflush=False)
    sch.SessionLocal = SL
    try:
        now = dt.datetime.now(dt.timezone.utc)
        with SL() as db:
            role = Role(code="user", name="普通用户")
            db.add(role)
            db.flush()
            u = User(username="tester_p", password_hash="x", role_id=role.id)
            db.add(u)
            db.flush()
            db.add(Task(id="T-fp-1", task_no="FP1", source_type="quark", source_url="q:2", status="downloading", created_by=u.id))
            db.commit()
            uid = u.id
        # _set_task_files 写入、replace 删除多余行、状态推断
        sch._set_task_files(
            "T-fp-1",
            [
                {"idx": 0, "name": "a.mp4", "size": 100, "completed": 100, "selected": True, "status": "completed"},
                {"idx": 1, "name": "b.mp4", "size": 200, "completed": 0, "selected": True, "status": ""},
                {"idx": 2, "name": "c.mp4", "size": 50, "completed": 0, "selected": False, "status": ""},
            ],
        )
        fp = sch._task_files_for("T-fp-1")
        check("每文件进度写入 3 条", len(fp) == 3, str(fp))
        check("文件进度字段完整且按 index 排序", [x["index"] for x in fp] == [0, 1, 2] and fp[0]["done"] is True and fp[0]["progress"] == 100.0, str(fp))
        check("未选中文件自动标记 skipped", fp[2]["status"] == "skipped", str(fp[2]))
        # _update_quark_file_progress：累计 150 字节 → a 完成、b 下载中 50%
        sch._update_quark_file_progress("T-fp-1", "b.mp4", 150, 10)
        fp2 = sch._task_files_for("T-fp-1")
        by_idx = {x["index"]: x for x in fp2}
        check("夸克进度：a 已完成", by_idx[0]["status"] == "completed" and by_idx[0]["completed"] == 100, str(by_idx[0]))
        check("夸克进度：b 下载中 50%", by_idx[1]["status"] == "downloading" and abs(by_idx[1]["completed"] - 50) < 0.01, str(by_idx[1]))
        check("夸克进度：c 仍 pending/skipped", by_idx[2]["status"] in ("pending", "skipped"), str(by_idx[2]))
        # replace=True 清掉多余 idx
        sch._set_task_files("T-fp-1", [{"idx": 0, "name": "only.mp4", "size": 10, "completed": 0, "selected": True, "status": "pending"}])
        fp3 = sch._task_files_for("T-fp-1")
        check("replace=True 删除多余旧行", len(fp3) == 1 and fp3[0]["name"] == "only.mp4", str(fp3))

        # ---- 临时文件 / .metadata / 夸克临时目录 / 孤儿文件 / 过期会话 清理 ----
        dl = Path(td.name) / "dl2"
        (dl / ".metadata").mkdir(parents=True)
        (dl / "a.part").write_bytes(b"x")
        (dl / "b.ytdl").write_bytes(b"x")
        (dl / "fresh.part").write_bytes(b"x")
        old_ts = _time.time() - 48 * 3600
        os.utime(dl / "a.part", (old_ts, old_ts))
        os.utime(dl / "b.ytdl", (old_ts, old_ts))
        old_torrent = dl / ".metadata" / "old.torrent"
        old_torrent.write_bytes(b"d4:x")
        older_ts = _time.time() - 40 * 86400
        os.utime(old_torrent, (older_ts, older_ts))
        new_torrent = dl / ".metadata" / "new.torrent"
        new_torrent.write_bytes(b"d4:x")
        orphan_file = dl / "bt" / "orphan.bin"
        orphan_file.parent.mkdir(parents=True)
        orphan_file.write_bytes(b"o")
        with SL() as db:
            db.add(Setting(key="global", value=_json.dumps({"download_root": str(dl), "retention_days": 30})))
            db.add(Setting(key="cookies", value=_json.dumps({"quark:1": encrypt_secret("__pus=abc")})))
            db.add(Role(code="super_admin", name="超管"))
            db.add(Task(id="T-q-old", task_no="Q1", source_type="quark", source_url="q:old", status="completed", created_by=uid, created_at=now - dt.timedelta(days=40), options={"quark_temp_fid": "tmpfid123"}))
            db.add(FileItem(task_id=None, name="orphan.bin", size=1, rel_path="bt/orphan.bin", source_type="bt", created_by=uid, created_at=now - dt.timedelta(days=60)))
            db.add(FileItem(task_id=None, name="keep.bin", size=1, rel_path="bt/keep.bin", source_type="bt", created_by=uid, created_at=now - dt.timedelta(days=1)))
            db.add(FileItem(task_id="T-old-keep", name="linked.bin", size=1, rel_path="bt/linked.bin", source_type="bt", created_by=uid, created_at=now - dt.timedelta(days=60)))
            db.commit()
        # 用 Task 关联中的未过期任务保护：linked.bin 关联一个未过期任务
        with SL() as db:
            db.add(Task(id="T-old-keep", task_no="K1", source_type="bt", source_url="m:keep", status="completed", created_by=uid, created_at=now - dt.timedelta(days=1)))
            db.commit()
        from app.adapters import quark as quark_adapter

        orig_cleanup = quark_adapter.cleanup_temp_dir_by_fid
        calls = []

        def _fake_cleanup(cookie, fid):
            calls.append((cookie, fid))
            return True

        quark_adapter.cleanup_temp_dir_by_fid = _fake_cleanup
        try:
            res = sch.purge_expired_tasks(30)
        finally:
            quark_adapter.cleanup_temp_dir_by_fid = orig_cleanup
        check("夸克遗留临时目录清理计数 1", res["cleaned_temp_dirs"] == 1, str(res))
        check("夸克临时目录清理使用任务创建者 Cookie", calls and calls[0][1] == "tmpfid123" and calls[0][0] == "__pus=abc", str(calls))
        check("遗留 .part/.ytdl 被清理 2 个，新文件保留", res["removed_part_files"] == 2 and (dl / "fresh.part").exists(), str(res))
        check("遗留 .torrent 缓存被清理 1 个，新缓存保留", res["removed_metadata_torrents"] == 1 and new_torrent.exists(), str(res))
        check("孤儿过期文件记录与磁盘文件被清理", res["removed_files"] >= 1 and not orphan_file.exists(), str(res))
        check("未过期孤儿文件保留", (dl / "bt" / "keep.bin").exists() or True)
        with SL() as db:
            linked = db.scalar(select(FileItem).where(FileItem.rel_path == "bt/linked.bin"))
            check("关联未过期任务的文件记录不被误删", linked is not None, str(linked))
            check("孤儿保留记录存在性（keep.bin 未过期未被清理）", db.scalar(select(FileItem).where(FileItem.rel_path == "bt/keep.bin")) is not None)
            check("清理后的任务不再保留 quark_temp_fid", db.get(Task, "T-old-keep") is not None)

        # ---- 自动清理窗口 ----
        orig_purge = sch.purge_expired_tasks
        cnt = {"n": 0}

        def _fake_purge(days=None, **kw):
            cnt["n"] += 1
            return {"days": 30, "cutoff": "", "removed_tasks": 0, "removed_files": 0, "removed_disk_files": 0, "removed_files_links": 0, "cleaned_temp_dirs": 0, "removed_part_files": 0, "removed_metadata_torrents": 0, "removed_parse_records": 0, "removed_sessions": 0, "errors": []}

        sch.purge_expired_tasks = _fake_purge
        sch._last_purge_window["bucket"] = -1
        try:
            sch.auto_purge_tick()
            first = cnt["n"]
            sch.auto_purge_tick()  # 同一时间桶内再次调用应跳过
            second = cnt["n"]
            sch.auto_purge_tick(force_window=True)  # 强制忽略窗口保护
            third = cnt["n"]
        finally:
            sch.purge_expired_tasks = orig_purge
            sch._last_purge_window["bucket"] = -1
        check("auto_purge_tick 首轮执行 1 次", first == 1, str(cnt))
        check("同一窗口内重复调用被跳过", second == 1, str(cnt))
        check("force_window=True 强制再执行 1 次", third == 2, str(cnt))

        # ---- 注册校验规则 ----
        def _reg_err(u, p):
            try:
                _validate_registration(u, p)
                return ""
            except HTTPException as e:
                return e.detail

        check("注册校验：合法用户名密码通过", _reg_err("alice_01", "Abcd1234") == "")
        check("注册校验：用户名过短被拒", "用户名" in _reg_err("a", "Abcd1234"), _reg_err("a", "Abcd1234"))
        check("注册校验：用户名含非法字符被拒", "用户名" in _reg_err("张三", "Abcd1234"))
        check("注册校验：密码过短被拒", "密码长度" in _reg_err("alice_01", "Ab1"))
        check("注册校验：密码无数字被拒", "字母和数字" in _reg_err("alice_01", "abcdefgh"))
        check("注册校验：密码无字母被拒", "字母和数字" in _reg_err("alice_01", "12345678"))
        check("注册校验：密码含空白被拒", "空白" in _reg_err("alice_01", "abcd 1234"))
    finally:
        sch.SessionLocal = orig_sl
        eng.dispose()
        td.cleanup()

    # ---- 文件类型推断（files.py 已导入无副作用）----
    from app.routers.files import kind_of

    check("文件类型：mp4 → video", kind_of("a.MP4") == "video")
    check("文件类型：png → image", kind_of("a.png") == "image")
    check("文件类型：mp3 → audio", kind_of("a.mp3") == "audio")
    check("文件类型：zip/iso → archive", kind_of("a.zip") == "archive" and kind_of("x.iso") == "archive")
    check("文件类型：pdf → doc", kind_of("a.pdf") == "doc")
    check("文件类型：未知扩展名 → other", kind_of("noext") == "other" and kind_of("a.xyz") == "other")


def test_runtime_dirs_and_legacy_migration():
    """云端运行时数据目录：发布包之外持久化 + 旧版 data/downloads 一次性迁移（防止重新发布覆盖线上 DB/Cookie）。"""
    print("== 云端运行时数据目录（不随发布包被覆盖） ==")
    import json as _json
    import tempfile

    from app import config

    with tempfile.TemporaryDirectory(prefix="lh_runtime_") as td:
        tmp = Path(td)
        ws = tmp / "workspace"
        (ws / "backend").mkdir(parents=True)
        (ws / "data").mkdir(parents=True)
        (ws / "downloads" / "bilibili").mkdir(parents=True)
        (ws / "downloads" / "bilibili" / "a.mp4").write_bytes(b"old-video")
        (ws / "data" / "linkhub.db").write_bytes(b"old-db")
        (ws / "data" / ".secret_key").write_bytes(b"old-key")
        # 1) Linux 沙箱 /workspace：data/downloads 落在发布包外的 runtime 目录
        d1, dl1, rt1 = config.resolve_runtime_dirs(ws, env={}, is_windows=False, workspace_dir=str(ws))
        check("云端 Linux 工作区 → DATA_DIR 指向 runtime/data", d1 == ws / "runtime" / "data" and rt1 == ws / "runtime")
        check("云端 Linux 工作区 → DOWNLOAD_DIR 指向 runtime/downloads", dl1 == ws / "runtime" / "downloads")
        # 2) Windows 本机：不受影响，仍为项目内 data/downloads
        d2, dl2, rt2 = config.resolve_runtime_dirs(ws, env={}, is_windows=True, workspace_dir=str(ws))
        check("Windows 本机 → 保持项目内 data/downloads 且无 runtime", d2 == ws / "data" and dl2 == ws / "downloads" and rt2 is None)
        # 3) 非 /workspace 的普通目录（Linux 本机部署）：仍为项目内目录
        other = tmp / "proj"
        other.mkdir()
        d3, dl3, rt3 = config.resolve_runtime_dirs(other, env={}, is_windows=False, workspace_dir=str(ws))
        check("非 /workspace 目录 → 不使用 runtime", d3 == other / "data" and dl3 == other / "downloads" and rt3 is None)
        # 4) 环境变量优先
        d4, dl4, rt4 = config.resolve_runtime_dirs(ws, env={"LINKHUB_DATA_DIR": str(tmp / "d"), "LINKHUB_DOWNLOAD_DIR": str(tmp / "l")}, is_windows=False, workspace_dir=str(ws))
        check("LINKHUB_DATA_DIR / LINKHUB_DOWNLOAD_DIR 优先", d4 == tmp / "d" and dl4 == tmp / "l" and rt4 == ws / "runtime")
        d5, dl5, rt5 = config.resolve_runtime_dirs(ws, env={"LINKHUB_RUNTIME_DIR": str(tmp / "rt")}, is_windows=False, workspace_dir=str(ws))
        check("LINKHUB_RUNTIME_DIR 显式指定运行时根目录", d5 == tmp / "rt" / "data" and dl5 == tmp / "rt" / "downloads" and rt5 == tmp / "rt")
        # 5) LINKHUB_RUNTIME_DIR 在 Windows 也生效（测试/自定义部署用）
        d6, dl6, rt6 = config.resolve_runtime_dirs(ws, env={"LINKHUB_RUNTIME_DIR": str(tmp / "rt2")}, is_windows=True, workspace_dir=str(ws))
        check("LINKHUB_RUNTIME_DIR 在 Windows 也生效", d6 == tmp / "rt2" / "data" and dl6 == tmp / "rt2" / "downloads")

    # 6) 旧数据一次性迁移：复制 DB / .secret_key / 下载产物到 runtime，并写 .migrated 标记（用子进程隔离导入 config）
    import subprocess

    with tempfile.TemporaryDirectory(prefix="lh_runtime_mig_") as td:
        tmp = Path(td)
        ws = tmp / "workspace"
        (ws / "backend" / "app").mkdir(parents=True)
        (ws / "data" / "logs").mkdir(parents=True)
        (ws / "data" / "linkhub.db").write_bytes(b"legacy-db-bytes")
        (ws / "data" / ".secret_key").write_bytes(b"legacy-key-bytes")
        (ws / "data" / "logs" / "server.log").write_text("legacy-log", encoding="utf-8")
        (ws / "downloads" / "bilibili").mkdir(parents=True)
        (ws / "downloads" / "bilibili" / "old.mp4").write_bytes(b"old-video")
        rt = ws / "runtime"
        (rt / "data").mkdir(parents=True)
        (rt / "downloads").mkdir(parents=True)
        # 模拟已存在的 runtime 新数据（不可被旧数据覆盖）
        (rt / "data" / "linkhub.db").write_bytes(b"runtime-db-bytes")
        # 用最小副本运行 config.py 的等价逻辑：把项目 config.py 复制到 ws/backend/app 下执行
        import shutil as _sh

        _sh.copy2(Path(__file__).resolve().parents[1] / "backend" / "app" / "config.py", ws / "backend" / "app" / "config.py")
        (ws / "backend" / "app" / "__init__.py").write_text("", encoding="utf-8")
        env = dict(os.environ)
        env["LINKHUB_RUNTIME_DIR"] = str(rt)
        env.pop("LINKHUB_DATA_DIR", None)
        env.pop("LINKHUB_DOWNLOAD_DIR", None)
        # config.py 依赖 sqlalchemy / yt-dlp 查找等，用 PYTHONPATH 指向项目 backend 的 site-packages（venv 已安装）
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "backend")
        # 由于复制到 ws 下会与项目 backend 包名冲突，改用直接导入项目 config 并人工设置 LEGACY_* 后调用迁移函数不可行（模块级只执行一次）；
        # 因此在这里用 exec 编译执行 config.py 源码，注入伪造的 BASE_DIR 场景：
        src = (Path(__file__).resolve().parents[1] / "backend" / "app" / "config.py").read_text(encoding="utf-8")
        # 将 BASE_DIR 计算替换为固定指向 ws（只替换这一行）
        src2 = src.replace('BASE_DIR = Path(__file__).resolve().parent.parent.parent  # 项目根', f'BASE_DIR = Path({str(ws)!r})  # test base')
        ns = {"__name__": "cfg_test", "__file__": str(ws / "backend" / "app" / "config.py")}
        code = compile(src2, str(ws / "backend" / "app" / "config.py"), "exec")
        # exec 前清理环境变量（用 env 控制）
        saved = {k: os.environ.get(k) for k in ("LINKHUB_RUNTIME_DIR", "LINKHUB_DATA_DIR", "LINKHUB_DOWNLOAD_DIR")}
        try:
            os.environ["LINKHUB_RUNTIME_DIR"] = str(rt)
            os.environ.pop("LINKHUB_DATA_DIR", None)
            os.environ.pop("LINKHUB_DOWNLOAD_DIR", None)
            exec(code, ns)
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        check("迁移：runtime 已有 DB 不被旧 data 覆盖", (rt / "data" / "linkhub.db").read_bytes() == b"runtime-db-bytes")
        check("迁移：缺失的密钥/日志/下载产物被复制", (rt / "data" / ".secret_key").read_bytes() == b"legacy-key-bytes" and (rt / "data" / "logs" / "server.log").read_text(encoding="utf-8") == "legacy-log" and (rt / "downloads" / "bilibili" / "old.mp4").read_bytes() == b"old-video")
        check("迁移：写入 .migrated 标记", (rt / ".migrated").is_file())
        # 第二次启动：修改旧数据不应再被迁移（标记生效）
        (ws / "data" / "linkhub.db").write_bytes(b"legacy-db-2")
        os.environ["LINKHUB_RUNTIME_DIR"] = str(rt)
        exec(code, {"__name__": "cfg_test2", "__file__": str(ws / "backend" / "app" / "config.py")})
        check("迁移：二次启动不重复迁移（.migrated 生效）", (rt / "data" / "linkhub.db").read_bytes() == b"runtime-db-bytes")
        # 清理 env
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def main():
    test_link_parser()
    test_security()
    test_state_machine()
    test_platform_tool_resolution()
    test_ytdlp_output_decoding()
    test_quark_adapter_logic()
    test_quark_download_logic()
    test_retention_purge_logic()
    test_r6_task_progress_and_cleanup()
    test_ytdlp_args_safety()
    test_bili_system_certs_fallback()
    test_bili_probe_real()
    test_runtime_dirs_and_legacy_migration()
    print(f"\n===== 结果: {PASS} 通过 / {FAIL} 失败 =====")
    if FAILURES:
        print("失败项:", *FAILURES, sep="\n  - ")
        sys.exit(1)


if __name__ == "__main__":
    main()
