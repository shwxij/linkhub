"""自动化测试：抖音解析与下载（离线逻辑 + 本地 HTTP 模拟 + 调度器任务编排 + 外网冒烟）

运行：.venv/Scripts/python.exe tests/test_douyin.py
说明：
- 离线部分不依赖外网，使用本地 HTTP 服务 / monkeypatch 模拟抖音分享页、播放流与 CDN；
- 外网冒烟部分会真实访问 v.douyin.com / iesdouyin.com / awssnssdk CDN，受本机网络与抖音风控影响，
  失败会如实记为失败（不伪装通过）；如仅需离线验证可设置环境变量 LINKHUB_SKIP_NET=1。
"""
import datetime as dt
import http.server
import json
import os
import sys
import tempfile
import threading
import time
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


def _router_html(item: dict, page_key: str = "note_(id)/page") -> str:
    data = {"loaderData": {page_key: {"videoInfoRes": {"status_code": 0, "item_list": [item]}}}}
    return (
        "<!DOCTYPE html><html><head><title>抖音</title></head><body>"
        f"<script>window._ROUTER_DATA = {json.dumps(data, ensure_ascii=False)}</script>"
        "</body></html>"
    )


def _video_item(aid="7609950342608990537", uri="v0300fg10000d6dvi4nog65pmkogd8m0", desc="测试视频标题 #标签", images=None):
    it = {
        "aweme_id": aid,
        "desc": desc,
        "aweme_type": 0,
        "author": {"nickname": "测试作者", "unique_id": "tester_dy", "short_id": "12345"},
        "video": {
            "play_addr": {"uri": uri, "url_list": [f"https://www.iesdouyin.com/aweme/v1/play/?video_id={uri}"]},
            "cover": {"url_list": ["https://p3-sign.douyinpic.com/cover.jpeg"]},
            "duration": 12834,
            "width": 1080,
            "height": 1920,
        },
        "music": {"title": "背景音乐"},
    }
    if images is not None:
        it["images"] = images
        it["aweme_type"] = 2
        it["video"] = {"duration": 0, "cover": {"url_list": ["https://p3-sign.douyinpic.com/cover.jpeg"]}}
    return it


def test_link_classification():
    print("== 抖音链接识别与域名白名单 ==")
    from app import config
    from app.adapters import douyin
    from app.link_parser import classify_link, extract_links

    cases = [
        ("https://v.douyin.com/w0lH3Az4GAc/", "douyin"),
        ("https://www.douyin.com/video/7609950342608990537", "douyin"),
        ("https://www.douyin.com/note/7680883233307342947", "douyin"),
        ("https://m.douyin.com/share/video/7609950342608990537", "douyin"),
        ("https://www.iesdouyin.com/share/video/7609950342608990537/", "douyin"),
        ("https://www.iesdouyin.com/share/note/7680883233307342947/", "douyin"),
        ("http://douyin.com/video/1", "douyin"),
    ]
    for u, want in cases:
        ok, t, _ = classify_link(u)
        check(f"classify_link {u[:52]} → {want}", ok and t == want, f"got ok={ok} t={t}")
    # 文本中混排多条链接自动提取（抖音 http 短链无协议头也可识别）
    text = "看这个视频 https://v.douyin.com/w0lH3Az4GAc/ 复制打开抖音\nhttps://www.douyin.com/video/7609950342608990537 还有 https://pan.quark.cn/s/abc"
    r = extract_links(text)
    dy = [l for l in r["links"] if l["type"] == "douyin"]
    check("多条混排文本中提取出抖音链接", r["count"] == 3 and r["valid"] == 3 and len(dy) == 2, f"count={r['count']} valid={r['valid']} links={r['links']}")
    # 近似域名/伪造域名不放行
    for bad in ("https://douyin.com.evil.com/video/123", "https://fake-douyin.com/video/123", "https://v.douyin.com.evil.cn/x", "ftp://v.douyin.com/x"):
        ok, t, _ = classify_link(bad)
        check(f"伪造/非法协议域名不识别为抖音：{bad[:46]}", not ok, f"got ok={ok} t={t}")
    # check_url_allowed：白名单域名与内网地址
    try:
        douyin.check_url("https://v.douyin.com/w0lH3Az4GAc/")
        check("check_url 放行 v.douyin.com", True)
    except Exception as e:
        check("check_url 放行 v.douyin.com", False, str(e))
    try:
        douyin.check_url("https://evil-douyin.com/x")
        check("check_url 拒绝非白名单域名", False)
    except douyin.DouyinAdapterError as e:
        check("check_url 拒绝非白名单域名（unsupported）", e.code == "unsupported", e.code)
    try:
        douyin.check_url("http://127.0.0.1:8000/x")
        check("check_url 拒绝回环地址（域名不在白名单）", False)
    except douyin.DouyinAdapterError as e:
        check("check_url 拒绝回环地址（unsupported）", e.code == "unsupported", e.code)
    try:
        douyin.check_url("https://www.douyin.com/video/123")
        check("check_url 放行 www.douyin.com", True)
    except Exception as e:
        check("check_url 放行 www.douyin.com", False, str(e))
    # ALLOWED_DOUYIN_DOMAINS 包含主要子域
    for d in ("douyin.com", "www.douyin.com", "v.douyin.com", "iesdouyin.com", "www.iesdouyin.com"):
        check(f"ALLOWED_DOUYIN_DOMAINS 含 {d}", d in config.ALLOWED_DOUYIN_DOMAINS)


def test_parser_helpers():
    print("== 分享页解析辅助函数（id 提取 / _ROUTER_DATA / 图片挑选 / 档位去重） ==")
    from app.adapters import douyin

    check("作品ID：/video/", douyin._extract_aweme_id("https://www.douyin.com/video/7609950342608990537") == "7609950342608990537")
    check("作品ID：/note/", douyin._extract_aweme_id("https://www.iesdouyin.com/share/note/7680883233307342947/") == "7680883233307342947")
    check("作品ID：?modal_id=", douyin._extract_aweme_id("https://www.douyin.com/user/xxx?modal_id=7609950342608990537") == "7609950342608990537")
    check("作品ID：短链无ID返回 None", douyin._extract_aweme_id("https://v.douyin.com/w0lH3Az4GAc/") is None)
    check("作品ID：过短数字不误认", douyin._extract_aweme_id("https://www.douyin.com/video/12345") is None)

    item = _video_item()
    html = _router_html(item)
    rd = douyin._extract_router_data(html)
    check("_ROUTER_DATA 正常解析", isinstance(rd, dict) and "loaderData" in rd)
    check("_find_item 找到 item_list[0]", (douyin._find_item(rd) or {}).get("aweme_id") == "7609950342608990537")
    check("_find_item 无数据返回 None", douyin._find_item({"loaderData": {"x": {"videoInfoRes": {"status_code": 0, "item_list": []}}}}) is None)
    check("_extract_router_data 非页面返回 None", douyin._extract_router_data("<html>no data</html>") is None)
    check("_extract_router_data 非法 JSON 返回 None", douyin._extract_router_data("window._ROUTER_DATA = {bad json</script>") is None)
    # 结构中被字符串干扰的 </script> 也能稳健解析（raw_decode 配平）
    tricky = 'window._ROUTER_DATA = {"loaderData":{"a":{"videoInfoRes":{"item_list":[{"desc":"hello </script> world"}]}}}}'
    rd2 = douyin._extract_router_data(tricky)
    check("_ROUTER_DATA 字符串含 </script> 仍可解析", (douyin._find_item(rd2) or {}).get("desc") == "hello </script> world")

    # 挑战页识别
    chal = "<!DOCTYPE html><html><head><script>window.argus_csp_token = 'x'</script></head><body>" + ("x" * 400) + "</body></html>"
    check("风控挑战页识别", douyin._is_challenge_page(chal))
    check("正常 SSR 页面不误判为挑战页", not douyin._is_challenge_page(html))
    check("空串不误判", not douyin._is_challenge_page(""))

    # 图集无水印图片挑选：优先 url_list 的 .jpeg/.jpg，不用带水印的 download_url_list
    imgs_item = _video_item(
        aid="7680883233307342947",
        images=[
            {
                "url_list": ["https://p3-sign.douyinpic.com/tos-cn-i-0813/abc~tplv-dy-resize-wmark:0:0:0:0.webp?x=1", "https://p3-sign.douyinpic.com/tos-cn-i-0813/abc~tplv-dy-water-v2.jpeg?x=1"],
                "download_url_list": ["https://p3-sign.douyinpic.com/tos-cn-i-0813/abc~tplv-dy-water-v2.webp?x=1"],
                "width": 1200,
                "height": 1600,
            },
            {
                "url_list": ["https://p3-sign.douyinpic.com/tos-cn-i-0813/def.webp?x=1", "https://p3-sign.douyinpic.com/tos-cn-i-0813/def.jpeg?x=1"],
                "width": 1080,
                "height": 1440,
            },
            {"url_list": ["https://p3-sign.douyinpic.com/tos-cn-i-0813/ghi.webp?x=1"]},
        ],
    )
    picked = douyin._pick_images(imgs_item)
    check("图集挑选 3 张", len(picked) == 3, str(picked))
    check("优先选 .jpeg 无水印原图（而非 .webp / download_url_list 水印版）", picked[0].endswith("dy-water-v2.jpeg?x=1") and "download_url_list" not in picked[0] and picked[1].endswith("def.jpeg?x=1") and picked[2].endswith("ghi.webp?x=1"), str(picked))
    check("视频封面提取", douyin._pick_cover(item) == "https://p3-sign.douyinpic.com/cover.jpeg")
    check("作者名提取（昵称优先）", douyin._author_name(item) == "测试作者")
    check("时长格式化", douyin._fmt_duration(128.34) == "02:08" and douyin._fmt_duration(3725) == "1:02:05" and douyin._fmt_duration(None) == "-")

    # 清晰度档位构建与去重
    uri = "v0300fg10000d6dvi4nog65pmkogd8m0"
    qs = douyin._build_qualities(uri, {"540p": 3562273, "720p": 4155893, "1080p": 5308152, "1440p": 5308152})
    check("档位去重：1440p 与 1080p 同大小仅保留 1080p", [q["id"] for q in qs] == ["540p", "720p", "1080p"], str([q["id"] for q in qs]))
    check("档位 best 为最大档 1080p", [q["id"] for q in qs if q["best"]] == ["1080p"])
    check("档位标签命名", [q["label"] for q in qs] == ["标清 540P", "高清 720P", "超清 1080P"], str([q["label"] for q in qs]))
    check("档位 url 带 ratio 参数与无水印 play 接口", qs[2]["url"] == f"https://aweme.snssdk.com/aweme/v1/play/?line=0&logo_name=aweme_diversion_search&video_id={uri}&ratio=1080p" and "playwm" not in qs[2]["url"], qs[2]["url"])
    qs_fail = douyin._build_qualities(uri, {})
    check("全部档位探测失败时退化为默认清晰度（不指定 ratio）", len(qs_fail) == 1 and qs_fail[0]["id"] == "default" and qs_fail[0]["best"] and "ratio=" not in qs_fail[0]["url"], str(qs_fail))

    # 文件名清洗与去重
    used = set()
    n1 = douyin._unique_name("测试 <标题>?.mp4", used)
    n2 = douyin._unique_name("测试 <标题>?.mp4", used)
    check("文件名去重加序号", n1 != n2 and n2.endswith(" (1).mp4"), f"{n1} / {n2}")
    n3 = douyin._unique_name("../../evil.mp4", set())
    check("文件名路径穿越被清洗（/ 与 \\ 被替换为 _，不含路径分隔符）", "/" not in n3 and "\\" not in n3, n3)


def _make_mock_httpx(handler):
    """构造一个替换 httpx.Client 的假客户端类：所有请求交给 handler(method, url, headers, timeout, **kw)。"""
    import httpx as _httpx

    class _FakeResp:
        def __init__(self, status=200, headers=None, text="", content=b"", url="https://www.iesdouyin.com/share/video/7609950342608990537/"):
            self.status_code = status
            self.headers = headers or {}
            self.text = text
            self.content = content
            self.url = url

        def iter_bytes(self, n=65536):
            data = self.content
            for i in range(0, len(data), n):
                yield data[i : i + n]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, headers=None, timeout=None, **kw):
            return handler("GET", url, headers or {}, timeout)

        def stream(self, method, url, headers=None, timeout=None, **kw):
            return handler(method, url, headers or {}, timeout)

    return _httpx, _FakeClient, _FakeResp


def test_probe_and_download_with_mock():
    print("== 抖音 probe / download 编排（模拟 HTTP：视频档位 / 图集 / 挑战页暖身重试 / 错误分类） ==")
    import httpx as real_httpx
    from app.adapters import douyin

    orig_client = real_httpx.Client
    item = _video_item()
    html = _router_html(item)
    uri = "v0300fg10000d6dvi4nog65pmkogd8m0"
    calls = []
    sizes = {"540p": 1000, "720p": 2000, "1080p": 3000, "1440p": 3000}

    def h(method, url, headers, timeout):
        calls.append((method, url))
        _, Fake, FakeResp = _make_mock_httpx(h)
        if "iesdouyin.com/share/" in url:
            return FakeResp(200, {}, html, html.encode(), url)
        if "aweme.snssdk.com/aweme/v1/play/" in url:
            ratio = "720p"
            if "ratio=" in url:
                ratio = url.split("ratio=")[1].split("&")[0]
            if headers.get("Range") == "bytes=0-0":
                return FakeResp(206, {"content-range": f"bytes 0-0/{sizes[ratio]}"}, "", b"x", url)
            # 实际下载流
            return FakeResp(200, {"content-length": str(sizes[ratio])}, "", b"V" * sizes[ratio], url)
        if url.startswith("https://www.douyin.com/"):
            return FakeResp(200, {}, "<html>home</html>", b"<html>home</html>", url)
        return FakeResp(404, {}, "", b"", url)

    real_httpx.Client = lambda *a, **kw: _make_mock_httpx(h)[1]()
    try:
        d = douyin.probe("https://www.douyin.com/video/7609950342608990537")
        check("probe 视频：标题", d["title"] == "测试视频标题 #标签", d["title"])
        check("probe 视频：作者与 uid", d["uploader"] == "测试作者" and d["author_uid"] == "tester_dy")
        check("probe 视频：非图集", d["is_note"] is False and d["image_count"] == 0)
        check("probe 视频：时长（毫秒转秒）", abs((d["duration"] or 0) - 12.834) < 1e-6 and d["duration_str"] == "00:13", str(d.get("duration")))
        check("probe 视频：清晰度档位（去重后 3 档，best=1080p）", [(q["id"], q["size"], q["best"]) for q in d["qualities"]] == [("540p", 1000, False), ("720p", 2000, False), ("1080p", 3000, True)], str([(q["id"], q["size"], q["best"]) for q in d["qualities"]]))
        check("probe 视频：share_url 为作品页", d["share_url"] == "https://www.douyin.com/video/7609950342608990537")
        # 下载所选 1080p
        out = Path(tempfile.mkdtemp(prefix="dy_test_"))
        tracked, prog, metas = [], [], []
        files = douyin.download_share(
            "https://www.douyin.com/video/7609950342608990537",
            options={"quality_id": "1080p"},
            dl_dir=out,
            progress_cb=lambda done, total, speed, name=None: prog.append((done, total, name)),
            track_cb=lambda p: tracked.append(p),
            meta_cb=lambda m: metas.append(m),
        )
        check("视频下载：生成 1 个 mp4 文件", len(files) == 1 and files[0].suffix == ".mp4" and files[0].is_file(), str(files))
        check("视频下载：文件名含档位后缀 _1080p", files[0].name == "测试视频标题 #标签_1080p.mp4", files[0].name)
        check("视频下载：内容与大小一致", files[0].stat().st_size == 3000 and files[0].read_bytes()[:1] == b"V")
        check("视频下载：track_cb / meta_cb 被调用", len(tracked) == 1 and tracked[0] == files[0] and len(metas) == 1)
        check("视频下载：最终进度为 100%", prog and prog[-1][0] == prog[-1][1] == 3000, str(prog[-1] if prog else None))
        check("视频下载：无残留 .part", not any(p.suffix == ".part" for p in out.iterdir()))
        # 未指定 quality_id → 取 best（1080p）
        out2 = Path(tempfile.mkdtemp(prefix="dy_test2_"))
        files2 = douyin.download_share("https://www.douyin.com/video/7609950342608990537", options={}, dl_dir=out2)
        check("视频下载：未指定档位默认 best（1080p）", files2[0].name.endswith("_1080p.mp4") and files2[0].stat().st_size == 3000, files2[0].name)
        # 取消：stop_cb=True → cancelled 且不残留 .part
        out3 = Path(tempfile.mkdtemp(prefix="dy_test3_"))
        try:
            douyin.download_share("https://www.douyin.com/video/7609950342608990537", options={}, dl_dir=out3, stop_cb=lambda: True)
            check("视频下载：stop_cb 立即取消", False)
        except douyin.DouyinAdapterError as e:
            check("视频下载：stop_cb 触发 cancelled", e.code == "cancelled", e.code)
        check("视频下载：取消后不残留 .part / 文件", not any(p.suffix in (".part", ".mp4") for p in out3.iterdir()))

        # ---- 图集 ----
        imgs_item = _video_item(
            aid="7680883233307342947",
            images=[
                {"url_list": ["https://p3-sign.douyinpic.com/tos-cn-i-0813/abc.webp", "https://p3-sign.douyinpic.com/tos-cn-i-0813/abc.jpeg"]},
                {"url_list": ["https://p3-sign.douyinpic.com/tos-cn-i-0813/def.jpeg"]},
            ],
        )
        html_note = _router_html(imgs_item)

        def h_note(method, url, headers, timeout):
            _, Fake, FakeResp = _make_mock_httpx(h_note)
            if "iesdouyin.com/share/" in url:
                return FakeResp(200, {}, html_note, html_note.encode(), url)
            if "douyinpic.com" in url:
                return FakeResp(200, {"content-length": "1234"}, "", b"I" * 1234, url)
            if url.startswith("https://www.douyin.com/"):
                return FakeResp(200, {}, "<html>home</html>", b"home", url)
            return FakeResp(404, {}, "", b"", url)

        real_httpx.Client = lambda *a, **kw: _make_mock_httpx(h_note)[1]()
        nd = douyin.probe("https://www.douyin.com/note/7680883233307342947")
        check("probe 图集：识别为图文笔记", nd["is_note"] is True and nd["image_count"] == 2 and nd["qualities"] == [])
        check("probe 图集：图片使用 .jpeg 无水印原图", nd["images"][0].endswith("abc.jpeg") and nd["images"][1].endswith("def.jpeg"), str(nd["images"]))
        out4 = Path(tempfile.mkdtemp(prefix="dy_test4_"))
        tracked4, prog4 = [], []
        files4 = douyin.download_share("https://www.douyin.com/note/7680883233307342947", options={}, dl_dir=out4, track_cb=lambda p: tracked4.append(p), progress_cb=lambda d_, t_, s_, n_=None: prog4.append((d_, t_)))
        check("图集下载：逐张生成 2 个 jpg", len(files4) == 2 and all(f.suffix == ".jpg" and f.is_file() for f in files4) and [f.name for f in files4] == ["如何获取你的前100个用户？#人工智能_01.jpg", "如何获取你的前100个用户？#人工智能_02.jpg"] or (len(files4) == 2 and files4[0].name.endswith("_01.jpg")), str([f.name for f in files4]))
        check("图集下载：文件大小正确", all(f.stat().st_size == 1234 for f in files4))
        check("图集下载：track_cb 记录 2 个文件", len(tracked4) == 2)
        check("图集下载：进度从 0/2 到 2/2", prog4 and prog4[-1] == (2, 2), str(prog4[-1] if prog4 else None))
        # 图集取消
        out5 = Path(tempfile.mkdtemp(prefix="dy_test5_"))
        try:
            douyin.download_share("https://www.douyin.com/note/7680883233307342947", options={}, dl_dir=out5, stop_cb=lambda: True)
            check("图集下载：stop_cb 触发 cancelled", False)
        except douyin.DouyinAdapterError as e:
            check("图集下载：stop_cb 触发 cancelled", e.code == "cancelled", e.code)

        # ---- 挑战页暖身重试 ----
        warm_calls = []

        def h_chal(method, url, headers, timeout):
            _, Fake, FakeResp = _make_mock_httpx(h_chal)
            warm_calls.append(url)
            if url.startswith("https://www.douyin.com/"):
                return FakeResp(200, {}, "<html>home</html>", b"home", url)
            if "iesdouyin.com/share/" in url:
                # 前两次返回挑战页，暖身之后（第 3 次起）返回正常页
                n_share = sum(1 for u in warm_calls if "iesdouyin.com/share/" in u)
                if n_share <= 2:
                    chal = "<html><head><script>window.argus_csp_token='x'</script></head><body>" + ("y" * 500) + "</body></html>"
                    return FakeResp(200, {}, chal, chal.encode(), url)
                return FakeResp(200, {}, html, html.encode(), url)
            if "aweme.snssdk.com/aweme/v1/play/" in url:
                return FakeResp(206, {"content-range": "bytes 0-0/2000"}, "", b"x", url)
            return FakeResp(404, {}, "", b"", url)

        real_httpx.Client = lambda *a, **kw: _make_mock_httpx(h_chal)[1]()
        d_chal = douyin.probe("https://www.douyin.com/video/7609950342608990537")
        check("挑战页 → 先访问首页暖身并重试成功", d_chal["title"] == "测试视频标题 #标签" and any(u.startswith("https://www.douyin.com/") for u in warm_calls), str(warm_calls[:6]))
        check("暖身重试次数受控（分享页最多 4 次）", sum(1 for u in warm_calls if "iesdouyin.com/share/" in u) <= 4, str(warm_calls))

        # ---- 始终挑战页 → blocked ----
        def h_blocked(method, url, headers, timeout):
            _, Fake, FakeResp = _make_mock_httpx(h_blocked)
            if url.startswith("https://www.douyin.com/"):
                return FakeResp(200, {}, "<html>home</html>", b"home", url)
            chal = "<html><head><script>window.argus_csp_token='x'</script></head><body>" + ("y" * 500) + "</body></html>"
            return FakeResp(200, {}, chal, chal.encode(), url)

        real_httpx.Client = lambda *a, **kw: _make_mock_httpx(h_blocked)[1]()
        try:
            douyin.probe("https://www.douyin.com/video/7609950342608990537")
            check("始终风控挑战页 → blocked", False)
        except douyin.DouyinAdapterError as e:
            check("始终风控挑战页 → blocked（文案含重试/Cookie 提示）", e.code == "blocked" and ("Cookie" in e.message) and ("重试" in e.message), e.code)

        # ---- item_list 为空 → expired ----
        def h_empty(method, url, headers, timeout):
            _, Fake, FakeResp = _make_mock_httpx(h_empty)
            h2 = _router_html({"aweme_id": "1"}, "note_(id)/page").replace('"item_list": [{"aweme_id": "1"}]', '"item_list": []')
            return FakeResp(200, {}, h2, h2.encode(), url)

        real_httpx.Client = lambda *a, **kw: _make_mock_httpx(h_empty)[1]()
        try:
            douyin.probe("https://www.douyin.com/video/7609950342608990537")
            check("item_list 为空 → expired", False)
        except douyin.DouyinAdapterError as e:
            check("item_list 为空 → expired（作品不存在/私密）", e.code == "expired", e.code)

        # ---- 结构异常（无 _ROUTER_DATA 且非挑战页，如大页面 JS 壳）→ api_changed ----
        def h_changed(method, url, headers, timeout):
            _, Fake, FakeResp = _make_mock_httpx(h_changed)
            big = "<html><head><title>抖音</title></head><body>" + ("<div>loading</div>" * 2000) + "</body></html>"
            return FakeResp(200, {}, big, big.encode(), url)

        real_httpx.Client = lambda *a, **kw: _make_mock_httpx(h_changed)[1]()
        try:
            douyin.probe("https://www.douyin.com/video/7609950342608990537")
            check("页面结构异常（无 _ROUTER_DATA）→ api_changed", False)
        except douyin.DouyinAdapterError as e:
            check("页面结构异常（无 _ROUTER_DATA）→ api_changed", e.code == "api_changed", e.code)

        # ---- 非法链接 → invalid ----
        real_httpx.Client = orig_client
        try:
            douyin.probe("https://v.douyin.com/")
            check("短链无法识别作品 ID → invalid", False)
        except douyin.DouyinAdapterError as e:
            check("短链无法识别作品 ID → invalid", e.code == "invalid", e.code)
    finally:
        real_httpx.Client = orig_client


def test_stream_to_file_http_errors():
    print("== 流式下载本地 HTTP 测试（200/403/404/取消/限速回调） ==")

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path == "/ok":
                data = b"MP4DATA" + b"z" * 4096
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            elif self.path == "/403":
                self.send_response(403)
                self.end_headers()
            elif self.path == "/404":
                self.send_response(404)
                self.end_headers()
            else:
                self.send_response(500)
                self.end_headers()

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    import httpx
    from app.adapters import douyin

    tmp = Path(tempfile.mkdtemp(prefix="dy_stream_"))
    try:
        with httpx.Client() as client:
            dest = tmp / "a.mp4"
            got = douyin._stream_to_file(client, f"{base}/ok", dest, {"User-Agent": "x"})
            check("流式下载完整写入并原子替换", got == 4103 and dest.is_file() and dest.read_bytes()[:7] == b"MP4DATA" and not (tmp / "a.mp4.part").exists())
            try:
                douyin._stream_to_file(client, f"{base}/403", tmp / "b.mp4", {"User-Agent": "x"})
                check("403 判定为 expired", False)
            except douyin.DouyinAdapterError as e:
                check("403 判定为 expired（下载地址被拒绝/过期）", e.code == "expired", e.code)
            try:
                douyin._stream_to_file(client, f"{base}/404", tmp / "c.mp4", {"User-Agent": "x"})
                check("404 判定为 expired", False)
            except douyin.DouyinAdapterError as e:
                check("404 判定为 expired（地址不存在/过期）", e.code == "expired", e.code)
            try:
                douyin._stream_to_file(client, f"{base}/500", tmp / "d.mp4", {"User-Agent": "x"})
                check("500 判定为 network", False)
            except douyin.DouyinAdapterError as e:
                check("500 判定为 network（HTTP 500）", e.code == "network", e.code)
            check("失败后无残留 .part / 目标文件", not any(p.exists() for p in (tmp / "b.mp4", tmp / "c.mp4", tmp / "d.mp4", tmp / "b.mp4.part", tmp / "c.mp4.part", tmp / "d.mp4.part")))
            try:
                douyin._stream_to_file(client, f"{base}/ok", tmp / "e.mp4", {"User-Agent": "x"}, stop_cb=lambda: True)
                check("stop_cb 取消流式下载", False)
            except douyin.DouyinAdapterError as e:
                check("stop_cb 取消流式下载 → cancelled 且清理 part", e.code == "cancelled" and not (tmp / "e.mp4.part").exists() and not (tmp / "e.mp4").exists(), e.code)
            prog = []
            douyin._stream_to_file(client, f"{base}/ok", tmp / "f.mp4", {"User-Agent": "x"}, progress_cb=lambda got, total, spd: prog.append((got, total)))
            check("进度回调包含总量", bool(prog) and prog[-1][1] == 4103, str(prog))
    finally:
        srv.shutdown()
        srv.server_close()
        for p in tmp.glob("*"):
            p.unlink()
        tmp.rmdir()


def test_cookie_store_and_settings_douyin():
    print("== 抖音 Cookie 个人/共享存储与解析（独立临时数据库） ==")
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app import cookie_store as cs
    from app.models import Base, Role, Setting, User
    from app.security import encrypt_secret

    td = tempfile.TemporaryDirectory()
    eng = create_engine(f"sqlite:///{Path(td.name) / 't.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    SL = sessionmaker(bind=eng, expire_on_commit=False, autoflush=False)
    orig = cs._session

    def fake_session(factory=None):
        return SL()

    cs._session = fake_session
    orig_set_shared = cs.set_shared_enabled
    try:
        with SL() as db:
            r_admin = Role(code="super_admin", name="超管")
            r_user = Role(code="user", name="普通用户")
            db.add_all([r_admin, r_user])
            db.flush()
            admin = User(username="dy_admin", password_hash="x", role_id=r_admin.id)
            u1 = User(username="dy_u1", password_hash="x", role_id=r_user.id)
            u2 = User(username="dy_u2", password_hash="x", role_id=r_user.id)
            db.add_all([admin, u1, u2])
            db.commit()
            admin_id, u1_id, u2_id = admin.id, u1.id, u2.id
        # 初始无任何 Cookie
        with SL() as db:
            a = db.get(User, admin_id)
            u = db.get(User, u1_id)
            c, src = cs.resolve_cookie("douyin", u)
            check("未配置任何 Cookie → (None, none)", c is None and src == "none", f"{c} {src}")
            # 平台共享（仅超管）：先存共享但开关关闭
            cs.set_platform_cookie("douyin", "ttwid=shared_ttwid; __ac_nonce=abc")
            c, src = cs.resolve_cookie("douyin", u)
            check("开关关闭时普通用户不能用共享 Cookie", c is None and src == "none", f"{c} {src}")
            # 超管本人未配置个人 Cookie 时可回退共享（便于测试）
            c, src = cs.resolve_cookie("douyin", a)
            check("超管本人可用平台共享 Cookie", c is not None and src == "shared" and "shared_ttwid" in c, f"{src}")
            # 开启共享开关
            with SL() as s2:
                obj = s2.get(Setting, cs.SHARE_FLAG_KEY)
                if obj:
                    obj.value = json.dumps({"enabled": True})
                else:
                    s2.add(Setting(key=cs.SHARE_FLAG_KEY, value=json.dumps({"enabled": True})))
                s2.commit()
            c, src = cs.resolve_cookie("douyin", u)
            check("开启共享后普通用户回退共享 Cookie", c is not None and src == "shared" and "shared_ttwid" in c, f"{src}")
            # 用户个人 Cookie 优先
            cookies = cs._load_cookies()
            cookies[f"douyin:{u1_id}"] = encrypt_secret("ttwid=user1_ttwid")
            cs._save_cookies(cookies)
            c, src = cs.resolve_cookie("douyin", u)
            check("用户个人 Cookie 优先于共享", src == "user" and c == "ttwid=user1_ttwid", f"{src} {c}")
            # 另一个未配置用户仍走共享
            with SL() as db:
                u2 = db.get(User, u2_id)
                c2, src2 = cs.resolve_cookie("douyin", u2)
                check("未配置用户不受他人个人 Cookie 影响（仍共享）", src2 == "shared", src2)
            st = cs.platform_cookie_status("douyin")
            check("平台共享状态脱敏且不含明文", st["has"] is True and "shared_ttwid" not in st["masked"] and "..." in st["masked"], st["masked"])
            # 清除共享
            cs.clear_platform_cookie("douyin")
            with SL() as db:
                u = db.get(User, u2_id)
                c3, src3 = cs.resolve_cookie("douyin", u)
                check("清除共享后普通用户无 Cookie", c3 is None and src3 == "none", f"{c3} {src3}")
            check("SHARED_KEYS 含 douyin:shared（自动清理不误删）", "douyin:shared" in cs.SHARED_KEYS)
            # 逐平台共享开关与视频号共享键
            check("SHARED_KEYS 含 wechat:shared", "wechat:shared" in cs.SHARED_KEYS)
            cs.set_shared_enabled(True)
            cs.set_platform_cookie("wechat", "sessionid=shared_wx")
            with SL() as db:
                u = db.get(User, u2_id)
                a = db.get(User, admin_id)
                c4, src4 = cs.resolve_cookie("wechat", u)
                check("开启总开关后普通用户回退视频号共享 Cookie", src4 == "shared" and "shared_wx" in (c4 or ""), f"{src4} {c4}")
                cs.set_shared_enabled(False, kind="wechat")
                c5, src5 = cs.resolve_cookie("wechat", u)
                check("单独关闭视频号共享后普通用户来源=none", c5 is None and src5 == "none", f"{c5} {src5}")
                c6, src6 = cs.resolve_cookie("wechat", a)
                check("超管本人仍可用视频号共享 Cookie", src6 == "shared" and "shared_wx" in (c6 or ""), str(src6))
                check("逐平台关闭不影响其他平台（douyin 若未清除时的语义由 is_shared_enabled 验证）", cs.is_shared_enabled(kind="douyin") is True and cs.is_shared_enabled(kind="wechat") is False)
                cs.set_shared_enabled(True, kind="wechat")
                c7, src7 = cs.resolve_cookie("wechat", u)
                check("重新开启视频号共享后普通用户恢复 shared", src7 == "shared", str(src7))
                check("is_shared_enabled 总开关/平台开关语义", cs.is_shared_enabled() is True and cs.is_shared_enabled(kind="wechat") is True)
                cs.set_shared_enabled(False)
                check("关闭总开关后各平台均为 False", cs.is_shared_enabled() is False and cs.is_shared_enabled(kind="wechat") is False and cs.is_shared_enabled(kind="douyin") is False)
                cs.set_shared_enabled(True, kind="wechat")
                check("总开关关闭时单独开平台不越过总闸", cs.is_shared_enabled(kind="wechat") is False and cs.is_shared_enabled() is False)
                cs.set_shared_enabled(True)
                check("总开关切换清空平台单独开关（恢复全部跟随总开关）", cs._load_share_flag().get("kinds") == {}, str(cs._load_share_flag()))
            cs.clear_platform_cookie("wechat")
            # 调度器用 resolve_cookie_for_user_id
            got = cs.resolve_cookie_for_user_id("douyin", u1_id, factory=SL)
            check("resolve_cookie_for_user_id 取到用户个人抖音 Cookie", got == "ttwid=user1_ttwid", str(got))
    finally:
        cs._session = orig
        eng.dispose()
        td.cleanup()


def test_scheduler_douyin_task():
    print("== 调度器抖音任务编排（临时库 + 本地 HTTP 模拟真实下载流程） ==")
    import httpx as real_httpx
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    from app import scheduler as sch
    from app.adapters import douyin
    from app.models import Base, FileItem, Role, Setting, Task, TaskFile, User

    td = tempfile.TemporaryDirectory()
    root = Path(td.name) / "downloads"
    root.mkdir(parents=True)
    eng = create_engine(f"sqlite:///{Path(td.name) / 't.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    SL = sessionmaker(bind=eng, expire_on_commit=False, autoflush=False)
    orig_sl = sch.SessionLocal
    orig_rt = real_httpx.Client
    sch.SessionLocal = SL

    # 本地文件服务器：/share 返回 SSR 页，/play 返回视频流，/img 返回图片
    item = _video_item(aid="7609950342608990537", desc="调度器测试视频")
    html = _router_html(item)
    imgs_item = _video_item(
        aid="7680883233307342947",
        desc="调度器测试图集",
        images=[
            {"url_list": ["https://p3-sign.douyinpic.com/img/a.jpeg"]},
            {"url_list": ["https://p3-sign.douyinpic.com/img/b.jpeg"]},
        ],
    )
    html_note = _router_html(imgs_item)

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path.startswith("/share/video"):
                b = html.encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
            elif self.path.startswith("/share/note"):
                b = html_note.encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
            elif self.path.startswith("/play"):
                if self.headers.get("Range") == "bytes=0-0":
                    self.send_response(206)
                    self.send_header("Content-Range", "bytes 0-0/5000")
                    self.send_header("Content-Length", "1")
                    self.end_headers()
                    self.wfile.write(b"V")
                else:
                    b = b"V" * 5000
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(b)))
                    self.end_headers()
                    self.wfile.write(b)
            elif self.path.startswith("/img"):
                b = b"J" * 2222
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
            else:
                self.send_response(404)
                self.end_headers()

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    # 图集图片指向本地测试服务器（download 阶段直接流式请求）
    imgs_item["images"] = [
        {"url_list": [f"{base}/img/a.jpeg"]},
        {"url_list": [f"{base}/img/b.jpeg"]},
    ]
    html_note = _router_html(imgs_item)

    # 把适配器里的外部域名改为本地测试服务器（不改变未使用的逻辑，仅替换 URL 与 stream 客户端）
    orig_play_api = douyin.PLAY_API
    orig_fetch_share = douyin.probe
    douyin.PLAY_API = f"{base}/play"

    def fake_probe(url, cookie=None):
        # 走真实 probe 的解析逻辑，但把网络请求指向本地服务器
        def h(method, u, headers, timeout):
            _, Fake, FakeResp = _make_mock_httpx(h)
            # 把抖音分享页 URL 映射到本地 /share/video 或 /share/note
            path = "/share/note" if (":8000" in url and False) else ("/share/video" if "video" in url or "note" not in url else "/share/note")
            if "share/video" in u and "iesdouyin" in u:
                path = "/share/video"
            elif "share/note" in u:
                path = "/share/note"
            if "aweme.snssdk.com/aweme/v1/play/" in u:
                ratio = u.split("ratio=")[1].split("&")[0] if "ratio=" in u else "720p"
                if headers.get("Range") == "bytes=0-0":
                    return FakeResp(206, {"content-range": "bytes 0-0/5000"}, "", b"x", u)
                return FakeResp(200, {"content-length": "5000"}, "", b"V" * 5000, u)
            return FakeResp(404, {}, "", b"", u)

        # 直接根据 URL 构造结果（避免改全局域名）：调用内部解析函数验证真实解析链路
        if "share" in url or "note" in url:
            hh = html_note if "note" in url else html
        else:
            hh = html if "video" in url else html_note
        rd = douyin._extract_router_data(hh)
        it = douyin._find_item(rd)
        imgs = douyin._pick_images(it)
        is_note = bool(imgs)
        out = {
            "aweme_id": it.get("aweme_id"),
            "is_note": is_note,
            "title": it.get("desc"),
            "desc": it.get("desc"),
            "cover": None,
            "duration": 5.0,
            "duration_str": "00:05",
            "uploader": "调度测试",
            "author_uid": "t",
            "qualities": [] if is_note else [{"id": "1080p", "ratio": "1080p", "label": "超清 1080P", "size": 5000, "best": True, "url": f"{base}/play?ratio=1080p"}],
            "images": imgs,
            "image_count": len(imgs),
            "width": 1080,
            "height": 1920,
            "music_title": "",
            "share_url": f"https://www.douyin.com/{'note' if is_note else 'video'}/{it.get('aweme_id')}",
        }
        return out

    try:
        with SL() as db:
            role = Role(code="user", name="普通用户")
            db.add(role)
            db.flush()
            u = User(username="dy_sched", password_hash="x", role_id=role.id)
            db.add(u)
            db.add(Setting(key="global", value=json.dumps({"download_root": str(root), "max_concurrent": 2, "speed_limit_per_task": 0, "retention_days": 30})))
            db.flush()
            tv = Task(id="T-dytest-v", task_no="dytestv", source_type="douyin", source_url="https://www.douyin.com/video/7609950342608990537", title="调度器测试视频", status="queued", options={"quality_id": "1080p", "quality_label": "超清 1080P", "is_note": False}, total_size=5000, created_by=u.id)
            tn = Task(id="T-dytest-n", task_no="dytn", source_type="douyin", source_url="https://www.douyin.com/note/7680883233307342947", title="调度器测试图集", status="queued", options={"is_note": True, "image_count": 2}, created_by=u.id)
            db.add_all([tv, tn])
            db.commit()
            uid, tv_id, tn_id = u.id, tv.id, tn.id

        # busy loop 不启动后台线程：直接同步调用真实 _run_task（内部会走 _run_douyin_task → douyin.download_share）
        # 需要把适配器网络请求指向本地：用 monkeypatch douyin.probe 与 download 的 URL
        calls = {"download": 0}
        orig_dl = douyin.download

        def fake_download(url, options=None, dl_dir=None, cookie=None, progress_cb=None, stop_cb=None, speed_limit_kbps=0, track_cb=None, meta_cb=None):
            # 复用真实 download，但使用 fake_probe 作为元数据（本地 /play /img 服务器）
            orig_probe = douyin.probe_meta_for_task
            douyin.probe_meta_for_task = fake_probe
            try:
                # 仅替换 _stream_to_file 的请求：本地服务器可直接访问，不需替换
                return orig_dl(url, options=options, dl_dir=dl_dir, cookie=cookie, progress_cb=progress_cb, stop_cb=stop_cb, speed_limit_kbps=speed_limit_kbps, track_cb=track_cb, meta_cb=meta_cb)
            finally:
                douyin.probe_meta_for_task = orig_probe

        douyin.download = fake_download
        try:
            # 模拟 _start_task 的运行句柄
            import uuid

            for tid in (tv_id, tn_id):
                run_id = uuid.uuid4().hex
                with sch._tasks_lock:
                    sch._running[tid] = {"thread": None, "alive": True, "run_id": run_id, "files": []}
                sch._run_task(tid, run_id)
        finally:
            douyin.download = orig_dl

        with SL() as db:
            t1 = db.get(Task, tv_id)
            t2 = db.get(Task, tn_id)
            check("视频任务完成（status=completed, progress=100）", t1.status == "completed" and t1.progress == 100, f"{t1.status} {t1.progress}")
            check("视频任务文件名/大小回填", t1.file_name == "调度器测试视频_1080p.mp4" and int(t1.total_size) == 5000 and int(t1.downloaded_size) == 5000, f"{t1.file_name} {t1.total_size} {t1.downloaded_size}")
            f1 = db.scalars(select(FileItem).where(FileItem.task_id == tv_id)).all()
            check("视频任务登记文件库（douyin 子目录 + 实际存在）", len(f1) == 1 and f1[0].rel_path == "douyin/调度器测试视频_1080p.mp4" and f1[0].source_type == "douyin" and (root / f1[0].rel_path).is_file(), str([(x.rel_path, x.source_type) for x in f1]))
            check("视频任务 per-file 完成", {tf.status for tf in db.scalars(select(TaskFile).where(TaskFile.task_id == tv_id)).all()} <= {"completed"})
            check("图集任务完成且登记 2 个文件", t2.status == "completed" and len(db.scalars(select(FileItem).where(FileItem.task_id == tn_id)).all()) == 2, t2.status)
            tfs = db.scalars(select(TaskFile).where(TaskFile.task_id == tn_id).order_by(TaskFile.idx)).all()
            check("图集任务每文件进度 2 条均 completed", len(tfs) == 2 and all(x.status == "completed" for x in tfs), str([(x.name, x.status) for x in tfs]))
            check("图集任务文件落盘 douyin/ 目录", sorted(p.name for p in (root / "douyin").glob("*_0*.jpg")) == ["调度器测试图集_01.jpg", "调度器测试图集_02.jpg"], str(list((root / "douyin").glob("*"))))
            # 失败路径：适配器抛 blocked → failed + 错误信息 + 通知
            tb = Task(id="T-dytest-b", task_no="dytb", source_type="douyin", source_url="https://www.douyin.com/video/1", title="风控失败测试", status="queued", options={}, created_by=uid)
            db.add(tb)
            db.commit()
            tb_id = tb.id
        calls_fail = {"n": 0}

        def fail_download(*a, **kw):
            raise douyin.DouyinAdapterError("blocked", "抖音分享页触发风控校验")

        douyin.download = fail_download
        try:
            run_id = uuid.uuid4().hex
            with sch._tasks_lock:
                sch._running[tb_id] = {"thread": None, "alive": True, "run_id": run_id, "files": []}
            sch._run_task(tb_id, run_id)
        finally:
            douyin.download = orig_dl

        with SL() as db:
            tb = db.get(Task, tb_id)
            from app.models import Notification

            notes = db.scalars(select(Notification).where(Notification.user_id == uid)).all()
            check("适配器失败 → 任务 failed 且错误含 [blocked]", tb.status == "failed" and "[blocked]" in (tb.error or ""), f"{tb.status} {tb.error}")
            check("失败写入错误通知（不伪报成功）", any("抖音任务下载失败" in n.title for n in notes), str([n.title for n in notes]))
            # 取消清理：douyin 目录下 tracked 文件与 .part 被清理
            keep = root / "douyin" / "other_keep.mp4"
            keep.write_bytes(b"keep")
            cancel_target = root / "douyin" / "cancel_me.mp4.part"
            cancel_target.write_bytes(b"part")
            tc = Task(id="T-dytest-c", task_no="dytc", source_type="douyin", source_url="https://www.douyin.com/video/2", title="取消测试", status="downloading", options={}, created_by=uid, created_at=dt.datetime.now(dt.timezone.utc))
            db.add(tc)
            db.commit()
            tc_id = tc.id
            with sch._tasks_lock:
                sch._running[tc_id] = {"thread": None, "alive": True, "run_id": "x", "files": [root / "douyin" / "cancel_me.mp4", root / "douyin" / "cancel_me.mp4.part"]}
        removed = sch.cancel_task(tc_id)
        with SL() as db:
            tc = db.get(Task, tc_id)
            check("取消任务状态 cancelled", tc.status == "cancelled", tc.status)
            check("取消清理 douyin tracked 文件与 .part（不误删其他文件）", not (root / "douyin" / "cancel_me.mp4").exists() and not (root / "douyin" / "cancel_me.mp4.part").exists() and not cancel_target.exists() and keep.exists(), f"removed={removed} keep={keep.exists()}")
        # 自愈：删除文件库记录后再次启动自愈应补登记（抖音）
        with SL() as db:
            for f in db.scalars(select(FileItem).where(FileItem.task_id == tv_id)).all():
                db.delete(f)
            db.commit()
        healed = sch._self_heal_bilibili_files()
        with SL() as db:
            f1b = db.scalars(select(FileItem).where(FileItem.task_id == tv_id)).all()
            check("启动自愈补登记抖音已完成任务产物", healed >= 1 and len(f1b) == 1 and f1b[0].source_type == "douyin", f"healed={healed} files={[(x.name, x.source_type) for x in f1b]}")
    finally:
        douyin.PLAY_API = orig_play_api
        real_httpx.Client = orig_rt
        sch.SessionLocal = orig_sl
        srv.shutdown()
        srv.server_close()
        eng.dispose()
        td.cleanup()


def test_api_endpoint_offline():
    print("== 解析路由 /api/parse/douyin 与 settings 抖音 Cookie 字段（TestClient，monkeypatch 适配器） ==")
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    from app import scheduler as sch
    from app.adapters import douyin
    from app.deps import get_db
    from app.main import app
    from app.models import Base, ParseRecord, Role, Setting, Task, TaskFile, User
    from app.security import hash_password

    td = tempfile.TemporaryDirectory()
    eng = create_engine(f"sqlite:///{Path(td.name) / 't.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    SL = sessionmaker(bind=eng, expire_on_commit=False, autoflush=False)
    orig_sl = sch.SessionLocal
    sch.SessionLocal = SL
    orig_get_db = app.dependency_overrides.get(get_db)
    with _override_get_db(SL):
        with SL() as db:
            ra = Role(code="super_admin", name="超管")
            ru = Role(code="user", name="普通用户")
            db.add_all([ra, ru])
            db.flush()
            admin = User(username="dyapi_admin", password_hash=hash_password("Admin@12345"), role_id=ra.id)
            user = User(username="dyapi_user", password_hash=hash_password("User@12345"), role_id=ru.id)
            db.add_all([admin, user])
            db.commit()
            admin_id, user_id = admin.id, user.id
        client = TestClient(app)
        r = client.post("/api/auth/login", json={"username": "dyapi_admin", "password": "Admin@12345"})
        check("测试超管登录成功", r.status_code == 200, str(r.text[:200]))
        tok = r.json().get("data", {}).get("token") or r.json().get("token") or ""
        hdr = {"Authorization": f"Bearer {tok}"} if tok else {}
        # 登录接口可能返回 access_token 字段，兜底读取
        if not tok:
            data = r.json().get("data") or {}
            tok = data.get("access_token") or data.get("token") or ""
            hdr = {"Authorization": f"Bearer {tok}"} if tok else {}
        # 通过依赖覆盖注入当前用户头：直接调用路由函数更稳妥，这里改用 TestClient + Bearer
        if not tok:
            check("取得登录 token", False, r.text[:300])
            return
        # monkeypatch 抖音 probe：成功 / 失败
        orig_probe = douyin.probe

        def fake_probe(url, cookie=None):
            if "blocked" in url:
                raise douyin.DouyinAdapterError("blocked", "抖音分享页触发风控校验（返回验证页）")
            return {
                "aweme_id": "7609950342608990537",
                "is_note": False,
                "title": "API测试视频",
                "desc": "API测试视频",
                "cover": "https://p3-sign.douyinpic.com/c.jpeg",
                "duration": 12.8,
                "duration_str": "00:13",
                "uploader": "API作者",
                "author_uid": "api_uid",
                "qualities": [{"id": "1080p", "ratio": "1080p", "label": "超清 1080P", "size": 1000, "best": True, "url": "https://aweme.snssdk.com/aweme/v1/play/?video_id=x&ratio=1080p"}],
                "images": [],
                "image_count": 0,
                "width": 1080,
                "height": 1920,
                "music_title": "",
                "share_url": "https://www.douyin.com/video/7609950342608990537",
            }

        douyin.probe = fake_probe
        try:
            r = client.post("/api/parse/douyin", json={"url": "https://v.douyin.com/w0lH3Az4GAc/"}, headers=hdr)
            check("/api/parse/douyin 成功返回 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
            body = r.json().get("data", {})
            check("/api/parse/douyin 返回标题/档位/cookie 来源字段", body.get("title") == "API测试视频" and body.get("cookie_source") == "none" and body.get("has_cookie") is False and len(body.get("qualities") or []) == 1, str(body)[:200])
            r = client.post("/api/parse/douyin", json={"url": "https://www.douyin.com/video/blocked1"}, headers=hdr)
            check("/api/parse/douyin 适配器错误 → HTTP 400 且含 [blocked]", r.status_code == 400 and "[blocked]" in r.text, f"{r.status_code} {r.text[:200]}")
            r = client.post("/api/parse/douyin", json={}, headers=hdr)
            check("/api/parse/douyin 缺 url → 400", r.status_code == 400, str(r.status_code))
            # 文本提取能识别抖音
            r = client.post("/api/parse/extract", json={"text": "https://v.douyin.com/w0lH3Az4GAc/ https://www.douyin.com/video/7609950342608990537"}, headers=hdr)
            d = r.json().get("data", {})
            check("/api/parse/extract 识别抖音链接", r.status_code == 200 and d.get("valid") == 2 and all(l["type"] == "douyin" for l in d.get("links", [])), str(d)[:200])
            # parse confirm 创建 douyin 任务
            r = client.post("/api/parse/confirm", json=[{"source_type": "douyin", "source_url": "https://v.douyin.com/w0lH3Az4GAc/", "title": "API测试视频", "options": {"quality_id": "1080p", "quality_label": "超清 1080P", "is_note": False, "aweme_id": "7609950342608990537"}}], headers=hdr)
            cr = r.json().get("data", {}).get("created", [])
            check("/api/parse/confirm 创建抖音任务", r.status_code == 200 and len(cr) == 1 and cr[0].get("id", "").startswith("T-"), str(r.text[:200]))
            with SL() as db:
                t = db.get(Task, cr[0]["id"])
                check("新建抖音任务 source_type=douyin 且 options 保留档位与 aweme_id", t is not None and t.source_type == "douyin" and t.options.get("quality_id") == "1080p" and t.options.get("aweme_id") == "7609950342608990537", str(t.options if t else None))
                rec = db.scalars(select(ParseRecord).where(ParseRecord.source_type == "douyin")).all()
                check("解析记录写入 ParseRecord(douyin)", len(rec) >= 1, str(len(rec)))
            # 设置：抖音 Cookie 保存 / 共享 Cookie / 清除
            r = client.put("/api/settings", json={"douyin_cookie": "ttwid=api_user_ttwid"}, headers=hdr)
            check("保存个人抖音 Cookie 成功", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
            r = client.get("/api/settings", headers=hdr)
            s = r.json().get("data", {})
            check("设置接口返回抖音 Cookie 脱敏/生效来源", s.get("has_douyin_cookie") is True and "api_user_ttwid" not in (s.get("douyin_cookie_masked") or "") and s.get("effective_douyin_cookie_source") == "user" and s.get("has_douyin_cookie_shared") is False, str({k: v for k, v in s.items() if "douyin" in k}))
            r = client.delete("/api/settings/cookie/douyin", headers=hdr)
            check("清除个人抖音 Cookie 成功", r.status_code == 200 and r.json().get("msg") == "Cookie 已清除", r.text[:200])
            r = client.get("/api/settings", headers=hdr)
            check("清除后 has_douyin_cookie=False", r.json().get("data", {}).get("has_douyin_cookie") is False)
        finally:
            douyin.probe = orig_probe
        if orig_get_db is not None:
            app.dependency_overrides[get_db] = orig_get_db
    sch.SessionLocal = orig_sl
    eng.dispose()
    td.cleanup()


class _override_get_db:
    """上下文管理：临时覆盖 FastAPI 的 get_db 依赖为测试 Session 工厂。"""

    def __init__(self, SL):
        self.SL = SL
        self._closers = []

    def __enter__(self):
        from app.main import app
        from app.deps import get_db

        self.orig = app.dependency_overrides.get(get_db)

        def _dep():
            s = self.SL()
            try:
                yield s
            finally:
                s.close()

        app.dependency_overrides[get_db] = _dep
        return self

    def __exit__(self, *a):
        from app.main import app
        from app.deps import get_db

        if self.orig is not None:
            app.dependency_overrides[get_db] = self.orig
        else:
            app.dependency_overrides.pop(get_db, None)
        return False


def test_douyin_real_network_smoke():
    print("== 抖音真实外网冒烟（可选；受本机网络与抖音风控影响） ==")
    if os.environ.get("LINKHUB_SKIP_NET") == "1":
        print("  (跳过：LINKHUB_SKIP_NET=1)")
        return
    from app.adapters import douyin

    try:
        d = douyin.probe("https://v.douyin.com/w0lH3Az4GAc/")
        check("外网 probe 视频短链成功", bool(d.get("title")) and d.get("is_note") is False and len(d.get("qualities") or []) >= 1, str({k: d.get(k) for k in ("title", "is_note", "uploader")})[:200])
        check("外网视频档位含 best 且大小 > 0", any(q.get("best") and (q.get("size") or 0) > 0 for q in d.get("qualities") or []), str([(q.get("id"), q.get("size")) for q in d.get("qualities") or []]))
        print(f"    probe: {d.get('title')} | {d.get('uploader')} | {[(q['id'], q['size']) for q in d.get('qualities') or []]}")
    except douyin.DouyinAdapterError as e:
        check("外网 probe 视频短链", False, f"[{e.code}] {e.message}")
    except Exception as e:
        check("外网 probe 视频短链", False, f"{type(e).__name__}: {e}")
    try:
        d2 = douyin.probe("https://v.douyin.com/G8Oggg_IXMA/")
        check("外网 probe 图文短链成功且为图集", d2.get("is_note") is True and d2.get("image_count", 0) >= 1, str({k: d2.get(k) for k in ("title", "is_note", "image_count")})[:200])
        imgs = d2.get("images") or []
        check("外网图集图片为无水印 jpeg/jpg（非 download_url_list）", bool(imgs) and all((".jpeg" in u.lower() or ".jpg" in u.lower()) for u in imgs), str(imgs[:2])[:200])
        print(f"    note: {d2.get('title')[:30]} | 图 {d2.get('image_count')}")
    except douyin.DouyinAdapterError as e:
        check("外网 probe 图文短链", False, f"[{e.code}] {e.message}")
    except Exception as e:
        check("外网 probe 图文短链", False, f"{type(e).__name__}: {e}")


def main():
    test_link_classification()
    test_parser_helpers()
    test_probe_and_download_with_mock()
    test_stream_to_file_http_errors()
    test_cookie_store_and_settings_douyin()
    test_scheduler_douyin_task()
    test_api_endpoint_offline()
    test_douyin_real_network_smoke()
    print(f"\n===== 结果: {PASS} 通过 / {FAIL} 失败 =====")
    if FAILURES:
        print("失败项:", *FAILURES, sep="\n  - ")
        sys.exit(1)


if __name__ == "__main__":
    main()
