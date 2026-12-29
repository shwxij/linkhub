"""自动化测试：微信视频号分享链接解析与下载（全程 mock，不请求任何真实第三方接口）

运行：.venv/Scripts/python.exe tests/test_sph.py
覆盖：
- 分享链接规范化（分享文案提取 / 尾部标点 / http / 其他域名 / 非 /sph/ 拒绝；link_parser 识别）
- 缺 Cookie / 元宝 401/403 / 视频号 feed 401/403 → [auth_required] 视频号解析凭证缺失或已失效，请在设置中更新元宝 Cookie
- 成功解析（标题/描述/作者/封面/时长/清晰度顺序 h264→default→h265；返回不含直链）
- feed 异常（非 JSON、无 data、无 feedInfo、缺 exp 参数、playable_url 缺 token → api_changed / invalid）
- /api/parse/sph 路由（mock 适配器）、/api/parse/confirm 创建 sph 任务（options 含 share_url + quality_id，不含直链）
- 下载阶段重新解析（probe 1 次 + _probe_full 1 次，实际下载用最新直链）、Chrome UA + Referer 头、.part 清理
- 调度器 sph 任务编排（完成登记文件库 / 失败 / 取消清理 / 自愈）
- 解析历史隔离（普通用户看不到管理员与他人记录；响应 Cache-Control: no-store）
- 普通用户保存/清除个人视频号 Cookie（Fernet 加密、脱敏、互不可见；全局设置仍 403）
"""
import datetime as dt
import json
import os
import sys
import tempfile
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

PASS = 0
FAIL = 0
FAILURES = []

SHARE_URL = "https://weixin.qq.com/sph/abcXYZ123"


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        FAILURES.append(f"{name} {extra}")
        print(f"  [FAIL] {name} {extra}")


def _share_text(sid="abcXYZ123"):
    return f"@share-html#%E8%A7%86%E9%A2%91%E5%8F%B7%E8%A7%86%E9%A2%91:https://weixin.qq.com/sph/{sid}"


# ---------------- 1. 链接规范化 ----------------
def test_link_normalization():
    print("== 视频号分享链接规范化与域名白名单 ==")
    from app import config
    from app.adapters import sph
    from app.link_parser import classify_link, extract_links

    check("config 白名单仅含 weixin.qq.com", config.ALLOWED_SPH_DOMAINS == {"weixin.qq.com"}, str(config.ALLOWED_SPH_DOMAINS))
    check("分享文案中提取首个合法链接", sph.normalize_share_link(_share_text()) == SHARE_URL, sph.normalize_share_link(_share_text()))
    check("分享文案前后带文字与中文标点", sph.normalize_share_link("【视频号】" + _share_text() + "，快来看看吧！") == SHARE_URL)
    check("尾部英文标点被剥离", sph.normalize_share_link("看这个 https://weixin.qq.com/sph/abcXYZ123.,;!?") == SHARE_URL)
    check("尾部中文标点被剥离", sph.normalize_share_link("https://weixin.qq.com/sph/abcXYZ123。") == SHARE_URL)
    check("查询串与片段被去掉", sph.normalize_share_link("https://weixin.qq.com/sph/abcXYZ123?from=timeline#frag") == SHARE_URL)
    check("文案含多个链接时提取第一个合法视频号链接（跳过无关域名）", sph.normalize_share_link("https://example.com/a https://weixin.qq.com/sph/abcXYZ123") == SHARE_URL)
    check("文案含多个视频号链接时取第一个", sph.normalize_share_link("https://weixin.qq.com/sph/first11 和 https://weixin.qq.com/sph/second22") == "https://weixin.qq.com/sph/first11")
    try:
        sph.normalize_share_link("https://example.com/a https://example.org/sph/abcXYZ123")
        check("文案中无任何合法视频号链接 → 拒绝（不把任意 URL 当分享链接）", False)
    except sph.SphAdapterError as e:
        check("文案中无任何合法视频号链接 → 拒绝（不把任意 URL 当分享链接）", e.code == "invalid", f"{e.code} {e.message}")
    for name, bad, want in [
        ("http 协议拒绝", "http://weixin.qq.com/sph/abcXYZ123", "unsupported"),
        ("其他域名拒绝", "https://evil.com/sph/abcXYZ123", "invalid"),
        ("子域名/仿冒域名拒绝", "https://weixin.qq.com.evil.com/sph/abcXYZ123", "invalid"),
        ("非 /sph/ 路径拒绝", "https://weixin.qq.com/other/abc", "unsupported"),
        ("/sph/ 后为空拒绝", "https://weixin.qq.com/sph/", "unsupported"),
        ("含路径穿越字符拒绝", "https://weixin.qq.com/sph/../evil", "invalid"),
        ("纯文本无链接拒绝", "没有链接的文字", "invalid"),
        ("空字符串拒绝", "", "invalid"),
    ]:
        try:
            sph.normalize_share_link(bad)
            check(name, False, "未抛异常")
        except sph.SphAdapterError as e:
            check(name, e.code == want, f"{e.code} {e.message}")
    check("extract_sph_url 合法返回规范化链接", sph.extract_sph_url("x " + _share_text()) == SHARE_URL)
    check("extract_sph_url 非法返回 None 不抛异常", sph.extract_sph_url("https://example.com/sph/1") is None)
    # link_parser
    okc, typ, url = classify_link("https://weixin.qq.com/sph/abcXYZ123")
    check("classify_link 识别视频号", okc is True and typ == "sph" and url == SHARE_URL, f"{okc} {typ} {url}")
    okc2, typ2, _ = classify_link("https://evil.com/sph/abc")
    check("classify_link 拒绝非视频号域名", okc2 is False and typ2 == "unknown")
    r = extract_links("分享 " + _share_text() + " 还有 https://www.bilibili.com/video/BV1GJ411x7h7")
    links = r["links"]
    check("extract_links 识别分享文案中的视频号链接", any(l["type"] == "sph" and l["url"] == SHARE_URL for l in links), str(links))
    r2 = extract_links("文案 https://weixin.qq.com/sph/abcXYZ123，" + "。")
    check("extract_links 视频号链接去尾部中文标点", any(l["type"] == "sph" and l["url"] == SHARE_URL for l in r2["links"]), str(r2["links"]))


# ---------------- 2. HTTP mock 基础设施 ----------------
def _make_mock(handler):
    """替换 sph._new_client 的假客户端工厂：所有请求交给 handler(method, url, headers, json_body, timeout)。"""
    state = {"calls": []}

    class _Resp:
        def __init__(self, status=200, payload=None, text=None, headers=None, content=b"", url="https://x/"):
            self.status_code = status
            self.headers = headers or {}
            self._payload = payload
            self._text = text
            self.content = content
            self.url = url

        @property
        def text(self):
            if self._text is not None:
                return self._text
            return json.dumps(self._payload, ensure_ascii=False)

        def json(self):
            if self._payload is None:
                raise ValueError("not json")
            return self._payload

        def iter_bytes(self, n=65536):
            data = self.content
            for i in range(0, len(data), n):
                yield data[i : i + n]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _Client:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, json=None, headers=None, timeout=None, **kw):
            state["calls"].append(("POST", url, dict(headers or {}), json, timeout))
            return handler("POST", url, dict(headers or {}), json, timeout)

        def stream(self, method, url, headers=None, timeout=None, **kw):
            state["calls"].append((method, url, dict(headers or {}), None, timeout))
            return handler(method, url, dict(headers or {}), None, timeout)

    return state, _Resp, _Client


def _ok_feed(feed_info=None, playable="https://channels.weixin.qq.com/finder-preview/pages/feed?token=TOK123&eid=EID456", export_id="EXP999"):
    fi = feed_info if feed_info is not None else {
        "title": "视频号测试标题",
        "description": "这是视频号的描述文案\n第二行",
        "coverUrl": "https://cdn.example.com/cover_feed.jpg",
        "objectDesc": {
            "description": "这是视频号的描述文案\n第二行",
            "media": [
                {
                    "h264VideoInfo": {"videoUrl": "https://cdn.example.com/v/h264.mp4?sign=1"},
                    "videoUrl": "https://cdn.example.com/v/default.mp4?sign=1",
                    "h265VideoInfo": {"videoUrl": "https://cdn.example.com/v/h265.mp4?sign=1"},
                    "coverUrl": "https://cdn.example.com/cover.jpg",
                    "duration": 95,
                    "videoWidth": 1080,
                    "videoHeight": 1920,
                    "fileSize": 12345,
                }
            ],
            "contact": {"nickname": "测试视频号作者", "username": "sph_author_1"},
        },
    }
    return fi, playable, export_id


def _handler_factory(feed_info=None, playable=None, export_id=None, stream_bytes=b"V" * 4000, yuanbao_status=200, yuanbao_payload=None, feed_status=None, feed_payload=None, feed_raw_text=None, stream_status=200, anon_payload=None, anon_status=201):
    """假客户端 handler。

    feed_status 默认 None：当 feed_payload 为 dict 且含 errCode 时按成功处理；否则默认 201（实测线上 get_feed_info 返回 HTTP 201 Created）。
    匿名兜底请求：URL 相同但 JSON 含 shortUri（无 exportId）；默认 anon_payload=None 时返回 404 使兜底不生效（保持旧断言）。
    """
    fi, pl, eid = _ok_feed(feed_info, playable or "https://channels.weixin.qq.com/finder-preview/pages/feed?token=TOK123&eid=EID456", export_id or "EXP999")
    state_holder = {}

    def handler(method, url, headers, body, timeout):
        if "api/weixin/get_parse_result" in url:
            if yuanbao_payload is not None:
                return state_holder["Resp"](yuanbao_status, yuanbao_payload)
            if yuanbao_status != 200:
                return state_holder["Resp"](yuanbao_status, {"msg": "err"})
            return state_holder["Resp"](200, {"code": 0, "data": {"wx_export_id": eid, "playable_url": pl}})
        if "finder-preview/api/feed/get_feed_info" in url:
            # 匿名兜底请求：body 含 shortUri 且无 exportId
            if isinstance(body, dict) and "shortUri" in body and "exportId" not in body:
                if anon_payload is not None:
                    return state_holder["Resp"](anon_status, anon_payload)
                return state_holder["Resp"](404, {"errMsg": "no anon in this test"})
            if feed_raw_text is not None:
                return state_holder["Resp"](feed_status or 201, None, text=feed_raw_text)
            if feed_payload is not None:
                return state_holder["Resp"](feed_status if feed_status is not None else 201, feed_payload)
            if feed_status is not None and feed_status not in (200, 201):
                return state_holder["Resp"](feed_status, {"errMsg": "forbidden"})
            return state_holder["Resp"](feed_status or 201, {"errCode": 0, "data": {"feedInfo": fi}})
        if url.startswith("https://cdn.example.com/"):
            if stream_status != 200:
                return state_holder["Resp"](stream_status, None, text="", content=b"")
            return state_holder["Resp"](200, None, headers={"content-length": str(len(stream_bytes))}, content=stream_bytes)
        return state_holder["Resp"](404, {"error": "unexpected url"})

    state, Resp, Client = _make_mock(handler)
    state_holder["Resp"] = Resp
    return state, Client


def _with_client(Client):
    """上下文：monkeypatch sph._new_client 为返回假 Client 的工厂（并恢复）。"""
    from app.adapters import sph

    orig = sph._new_client
    sph._new_client = lambda timeout=None: Client()
    return orig


def test_auth_and_missing_cookie():
    print("== 缺 Cookie / 401 / 403 → 明确凭证错误 ==")
    from app.adapters import sph

    try:
        sph.probe(SHARE_URL, cookie=None)
        check("probe 缺 Cookie → auth_required", False)
    except sph.SphAdapterError as e:
        check("probe 缺 Cookie → auth_required 且文案符合规格", e.code == "auth_required" and e.message == "视频号解析凭证缺失或已失效，请在设置中更新元宝 Cookie", f"[{e.code}] {e.message}")
    out = Path(tempfile.mkdtemp(prefix="sph_test_"))
    try:
        sph.download_share(SHARE_URL, options={"quality_id": "h264"}, dl_dir=out, cookie=None)
        check("download_share 缺 Cookie → auth_required", False)
    except sph.SphAdapterError as e:
        check("download_share 缺 Cookie → auth_required 且文案一致", e.code == "auth_required" and e.message == sph.AUTH_MSG)
    check("缺 Cookie 时未创建任何文件", list(out.iterdir()) == [])
    # 元宝 401 / 403
    for st in (401, 403):
        state, Client = _handler_factory(yuanbao_status=st, yuanbao_payload={"msg": "未登录"})
        orig = _with_client(Client)
        try:
            try:
                sph.probe(SHARE_URL, cookie="hy_user=x; hy_token=y")
                check(f"元宝 HTTP {st} → auth_required", False)
            except sph.SphAdapterError as e:
                check(f"元宝 HTTP {st} → auth_required（明确文案）", e.code == "auth_required" and e.message == sph.AUTH_MSG, f"[{e.code}] {e.message}")
        finally:
            sph._new_client = orig
    # 响应体未登录语义（HTTP 200 但 code 非 0 且无 data）
    state, Client = _handler_factory(yuanbao_status=200, yuanbao_payload={"code": 1001, "msg": "登录已失效，请重新登录"})
    orig = _with_client(Client)
    try:
        try:
            sph.probe(SHARE_URL, cookie="hy_user=x")
            check("元宝返回登录失效语义 → auth_required", False)
        except sph.SphAdapterError as e:
            check("元宝返回登录失效语义 → auth_required", e.code == "auth_required" and e.message == sph.AUTH_MSG, f"[{e.code}] {e.message}")
    finally:
        sph._new_client = orig
    # feed 401 / 403
    for st in (401, 403):
        state, Client = _handler_factory(feed_status=st, feed_payload={"errMsg": "unauthorized"})
        orig = _with_client(Client)
        try:
            try:
                sph.probe(SHARE_URL, cookie="hy_user=x")
                check(f"feed HTTP {st} → auth_required", False)
            except sph.SphAdapterError as e:
                check(f"feed HTTP {st} → auth_required（明确文案）", e.code == "auth_required" and e.message == sph.AUTH_MSG, f"[{e.code}] {e.message}")
        finally:
            sph._new_client = orig
    # 下载流 401 / 403
    for st in (401, 403):
        state, Client = _handler_factory(stream_status=st)
        orig = _with_client(Client)
        out2 = Path(tempfile.mkdtemp(prefix="sph_test_stream_"))
        try:
            try:
                sph.download_share(SHARE_URL, options={"quality_id": "h264"}, dl_dir=out2, cookie="hy_user=x")
                check(f"视频流 HTTP {st} → auth_required", False)
            except sph.SphAdapterError as e:
                check(f"视频流 HTTP {st} → auth_required 且无残留 .part", e.code == "auth_required" and e.message == sph.AUTH_MSG and not any(p.suffix == ".part" for p in out2.iterdir()), f"[{e.code}] {e.message} files={list(out2.iterdir())}")
        finally:
            sph._new_client = orig


def test_probe_success_and_feed_errors():
    print("== 成功解析（mock）与 feed 异常（mock） ==")
    from app.adapters import sph

    state, Client = _handler_factory()
    orig = _with_client(Client)
    try:
        d = sph.probe("【视频号】" + _share_text() + " 复制打开", cookie="hy_user=abc; hy_token=def")
        check("probe 成功：标题", d["title"] == "视频号测试标题", d.get("title"))
        check("probe 成功：描述", d["description"].startswith("这是视频号的描述文案"), d.get("description"))
        check("probe 成功：作者与 uid", d["uploader"] == "测试视频号作者" and d["author_uid"] == "sph_author_1", f"{d.get('uploader')} {d.get('author_uid')}")
        check("probe 成功：封面/时长/宽高", d["cover"] == "https://cdn.example.com/cover.jpg" and d["duration"] == 95 and d["duration_str"] == "01:35" and d["width"] == 1080 and d["height"] == 1920, str({k: d.get(k) for k in ("cover", "duration", "width", "height")}))
        qs = d["qualities"]
        check("probe 清晰度顺序 h264 → default → h265（默认优先 h264）", [q["id"] for q in qs] == ["h264", "default", "h265"], str([q["id"] for q in qs]))
        check("probe 仅首个档位 best=True 且标注 H.264", qs[0]["best"] is True and qs[1]["best"] is False and qs[2]["best"] is False and "H.264" in qs[0]["label"], str([(q["id"], q["best"]) for q in qs]))
        check("probe 返回不含视频直链", "video_url" not in json.dumps(d) and "cdn.example.com/v/" not in json.dumps(d) and all("url" not in q for q in qs), json.dumps(d, ensure_ascii=False)[:300])
        check("probe share_url 为规范化链接", d["share_url"] == SHARE_URL, d.get("share_url"))
        # 校验请求：元宝
        c0 = state["calls"][0]
        check("元宝请求：POST 地址与 JSON 体", c0[0] == "POST" and c0[1] == "https://yuanbao.tencent.com/api/weixin/get_parse_result" and c0[3] == {"type": "video_channel_url", "url": SHARE_URL, "scene": 1}, str(c0[:2]) + " " + str(c0[3]))
        check("元宝请求：带 Cookie / Origin / Referer / Chrome UA", c0[2].get("Cookie") == "hy_user=abc; hy_token=def" and c0[2].get("Origin") == "https://yuanbao.tencent.com" and c0[2].get("Referer") == "https://yuanbao.tencent.com/" and "Chrome/" in c0[2].get("User-Agent", ""), str(c0[2])[:200])
        c1 = state["calls"][1]
        qs1 = parse_qs(urlparse(c1[1]).query)
        check("feed 请求：POST 地址与 _rid/_pageUrl 参数", c1[0] == "POST" and c1[1].startswith("https://channels.weixin.qq.com/finder-preview/api/feed/get_feed_info?_rid=") and "_pageUrl" in qs1 and qs1["_pageUrl"] == ["https://channels.weixin.qq.com/finder-preview/pages/feed"], c1[1][:180])
        rid = qs1.get("_rid", [""])[0]
        rp = rid.split("-")
        check("_rid 形如 unix秒hex-8位随机hex", len(rp) == 2 and len(rp[1]) == 8 and int(rp[0], 16) > 1600000000, rid)
        check("feed 请求 JSON：baseReq.generalToken + exportId 取 playable_url 的 eid（不是 wx_export_id=EXP999）", c1[3] == {"baseReq": {"generalToken": "TOK123"}, "exportId": "EID456"}, str(c1[3]))
        check("feed 请求与预览页 Referer 使用同一 eid（不是 wx_export_id）", c1[2].get("Referer") == "https://channels.weixin.qq.com/finder-preview/pages/feed?token=TOK123&eid=EID456" and "EXP999" not in json.dumps(c1[3] or {}), str(c1[2].get("Referer")))
        check("feed 请求不带元宝 Cookie", "Cookie" not in c1[2], str(c1[2].keys()))
        # 清晰度回退：无 h264 时 default 优先
        fi2 = {"title": "仅默认", "objectDesc": {"media": [{"videoUrl": "https://cdn.example.com/v/default.mp4", "h265VideoInfo": {"videoUrl": "https://cdn.example.com/v/h265.mp4"}}]}}
        state2, Client2 = _handler_factory(feed_info=fi2)
        o2 = _with_client(Client2)
        try:
            d2 = sph.probe(SHARE_URL, cookie="c=1")
            check("无 h264 时 default 优先、其次 h265", [q["id"] for q in d2["qualities"]] == ["default", "h265"] and d2["qualities"][0]["best"] is True, str([(q["id"], q["best"]) for q in d2["qualities"]]))
            check("无标题时取描述首行", d2["title"] == "仅默认")
        finally:
            sph._new_client = o2
        # 仅 h265
        fi3 = {"title": "仅H265", "objectDesc": {"media": [{"h265VideoInfo": {"videoUrl": "https://cdn.example.com/v/h265.mp4"}}]}}
        state3, Client3 = _handler_factory(feed_info=fi3)
        o3 = _with_client(Client3)
        try:
            d3 = sph.probe(SHARE_URL, cookie="c=1")
            check("仅 h265 时仍可选（best=True）", [q["id"] for q in d3["qualities"]] == ["h265"] and d3["qualities"][0]["best"] is True)
        finally:
            sph._new_client = o3
        # 时长毫秒换算
        fi4 = {"title": "毫秒时长", "objectDesc": {"media": [{"videoUrl": "https://cdn.example.com/v/d.mp4", "duration": 125000}]}}
        state4, Client4 = _handler_factory(feed_info=fi4)
        o4 = _with_client(Client4)
        try:
            d4 = sph.probe(SHARE_URL, cookie="c=1")
            check("时长毫秒自动换算为秒", d4["duration"] == 125 and d4["duration_str"] == "02:05", f"{d4['duration']} {d4['duration_str']}")
        finally:
            sph._new_client = o4
    finally:
        sph._new_client = orig

    # feed 异常场景
    cases = [
        ("feed 非 JSON → api_changed", dict(feed_raw_text="<html>error</html>"), "api_changed"),
        ("feed 无 data → api_changed", dict(feed_payload={"errCode": 0}), "api_changed"),
        ("feed 无 feedInfo → api_changed", dict(feed_payload={"errCode": 0, "data": {}}), "api_changed"),
        ("feed errCode 非 0 且非登录语义 → api_changed", dict(feed_payload={"errCode": 500, "errMsg": "server busy"}), "api_changed"),
        ("feed 500 → api_changed", dict(feed_status=500, feed_payload={"msg": "boom"}), "api_changed"),
        ("feed 302 → api_changed", dict(feed_status=302, feed_payload={}), "api_changed"),
    ]
    for name, kw, want in cases:
        state, Client = _handler_factory(**kw)
        orig = _with_client(Client)
        try:
            try:
                sph.probe(SHARE_URL, cookie="c=1")
                check(name, False, "未抛异常")
            except sph.SphAdapterError as e:
                check(name, e.code == want, f"[{e.code}] {e.message}")
        finally:
            sph._new_client = orig
    # playable_url 缺 token
    state, Client = _handler_factory(playable="https://channels.weixin.qq.com/finder-preview/pages/feed?eid=EID456")
    orig = _with_client(Client)
    try:
        try:
            sph.probe(SHARE_URL, cookie="c=1")
            check("playable_url 缺 token → api_changed", False)
        except sph.SphAdapterError as e:
            check("playable_url 缺 token → api_changed", e.code == "api_changed", f"[{e.code}] {e.message}")
    finally:
        sph._new_client = orig
    # playable_url 缺 eid → api_changed（exportId 必须来自 eid，缺失不能退回 wx_export_id）
    state, Client = _handler_factory(playable="https://channels.weixin.qq.com/finder-preview/pages/feed?token=TOK123")
    orig = _with_client(Client)
    try:
        try:
            sph.probe(SHARE_URL, cookie="c=1")
            check("playable_url 缺 eid → api_changed", False)
        except sph.SphAdapterError as e:
            check("playable_url 缺 eid → api_changed", e.code == "api_changed" and "eid" in e.message, f"[{e.code}] {e.message}")
    finally:
        sph._new_client = orig
    # feed HTTP 201 + 空 feed + data.errMsg={"type":2,"title":"此内容暂时无法播放"}（exportId 用错/内容受限时的实测响应）→ invalid
    state, Client = _handler_factory(feed_payload={"errCode": 0, "errMsg": "", "data": {"errMsg": {"type": 2, "title": "此内容暂时无法播放"}, "sceneInfo": {}}})
    orig = _with_client(Client)
    try:
        try:
            sph.probe(SHARE_URL, cookie="c=1")
            check("feed 201 + errMsg.type=2 无 feedInfo → invalid（内容暂不可播放）", False)
        except sph.SphAdapterError as e:
            check("feed 201 + errMsg.type=2 无 feedInfo → invalid（内容暂不可播放）", e.code == "invalid" and "此内容暂时无法播放" in e.message, f"[{e.code}] {e.message}")
    finally:
        sph._new_client = orig
    # feed HTTP 201 + 空 data.errMsg（无 title）→ api_changed（结构异常，不猜测）
    state, Client = _handler_factory(feed_payload={"errCode": 0, "data": {"errMsg": {"type": 0}}})
    orig = _with_client(Client)
    try:
        try:
            sph.probe(SHARE_URL, cookie="c=1")
            check("feed 201 + 空 errMsg 无 feedInfo → api_changed", False)
        except sph.SphAdapterError as e:
            check("feed 201 + 空 errMsg 无 feedInfo → api_changed", e.code == "api_changed", f"[{e.code}] {e.message}")
    finally:
        sph._new_client = orig
    # 元宝缺 wx_export_id / playable_url → invalid
    for name, data in [("元宝缺 wx_export_id → invalid", {"playable_url": "https://x/?token=t"}), ("元宝缺 playable_url → invalid", {"wx_export_id": "E1"})]:
        state, Client = _handler_factory(yuanbao_payload={"code": 0, "data": data})
        orig = _with_client(Client)
        try:
            try:
                sph.probe(SHARE_URL, cookie="c=1")
                check(name, False)
            except sph.SphAdapterError as e:
                check(name, e.code == "invalid", f"[{e.code}] {e.message}")
        finally:
            sph._new_client = orig
    # 元宝非 JSON / 非 200
    state, Client = _handler_factory(yuanbao_status=500, yuanbao_payload={"msg": "err"})
    orig = _with_client(Client)
    try:
        try:
            sph.probe(SHARE_URL, cookie="c=1")
            check("元宝 500 → api_changed", False)
        except sph.SphAdapterError as e:
            check("元宝 500 → api_changed", e.code == "api_changed", f"[{e.code}] {e.message}")
    finally:
        sph._new_client = orig
    # feedInfo 无可下载视频流 → invalid
    state, Client = _handler_factory(feed_info={"title": "无流", "objectDesc": {"media": [{"coverUrl": "https://cdn.example.com/c.jpg"}]}})
    orig = _with_client(Client)
    try:
        try:
            sph.probe(SHARE_URL, cookie="c=1")
            check("feedInfo 无可下载视频流 → invalid", False)
        except sph.SphAdapterError as e:
            check("feedInfo 无可下载视频流 → invalid", e.code == "invalid", f"[{e.code}] {e.message}")
    finally:
        sph._new_client = orig
    # 直链指向内网/非法地址 → api_changed（安全：不请求任意地址）
    for name, bad in [("直链为 localhost → 拒绝", "http://127.0.0.1/x.mp4"), ("直链为内网域名 → 拒绝", "http://foo.local/x.mp4"), ("直链为 file 协议 → 拒绝", "file:///etc/passwd")]:
        fi_bad = {"title": "bad", "objectDesc": {"media": [{"videoUrl": bad}]}}
        state, Client = _handler_factory(feed_info=fi_bad)
        orig = _with_client(Client)
        try:
            try:
                sph.probe(SHARE_URL, cookie="c=1")
                check(name, False)
            except sph.SphAdapterError as e:
                check(name, e.code == "api_changed" and bad not in json.dumps({"x": 1}), f"[{e.code}] {e.message}")
        finally:
            sph._new_client = orig


def test_download_reparses_and_headers():
    print("== 下载：开始时重新解析、Chrome UA + Referer、.part 清理 ==")
    from app.adapters import sph

    # 场景：预览拿到的是旧直链；下载开始时重新解析返回新直链，必须使用新直链
    calls_log = []

    def handler(method, url, headers, body, timeout):
        calls_log.append((method, url, headers, body))
        if "api/weixin/get_parse_result" in url:
            return _DL_Resp(200, {"code": 0, "data": {"wx_export_id": "EXP1", "playable_url": "https://channels.weixin.qq.com/finder-preview/pages/feed?token=T2&eid=E2"}})
        if "finder-preview/api/feed/get_feed_info" in url:
            # 每次解析都返回不同直链 sign：模拟直链时效（第二次为最新）
            sign = "fresh2" if sum(1 for x in calls_log if "get_feed_info" in x[1]) >= 2 else "stale1"
            fi = {
                "title": "重新解析测试/标题",
                "objectDesc": {"media": [{"h264VideoInfo": {"videoUrl": f"https://cdn.example.com/v/h264.mp4?sign={sign}"}, "videoUrl": f"https://cdn.example.com/v/default.mp4?sign={sign}"}]},
            }
            return _DL_Resp(200, {"errCode": 0, "data": {"feedInfo": fi}})
        if url.startswith("https://cdn.example.com/"):
            return _DL_Resp(200, None, headers={"content-length": "4000"}, content=b"V" * 4000, url=url)
        return _DL_Resp(404, {"err": "x"})

    state, Resp, Client = _make_mock(handler)
    _DL_Resp = Resp
    orig_new = sph._new_client
    orig_probe = sph.probe
    sph._new_client = lambda timeout=None: Client()
    try:
        out = Path(tempfile.mkdtemp(prefix="sph_dl_"))
        d = sph.probe(SHARE_URL, cookie="hy_user=u")
        check("预览阶段返回 h264 且不含直链", [q["id"] for q in d["qualities"]] == ["h264", "default"] and "stale1" not in json.dumps(d))
        n_preview_feed = sum(1 for x in calls_log if "get_feed_info" in x[1])
        tracked, prog, metas = [], [], []
        files = sph.download_share(
            SHARE_URL,
            options={"quality_id": "h264"},
            dl_dir=out,
            cookie="hy_user=u",
            progress_cb=lambda done, total, speed, name=None: prog.append((done, total, speed, name)),
            track_cb=lambda p: tracked.append(p),
            meta_cb=lambda m: metas.append(m),
        )
        n_total_feed = sum(1 for x in calls_log if "get_feed_info" in x[1])
        check("下载开始时重新解析（feed 请求次数 +1）", n_total_feed == n_preview_feed + 1, f"{n_preview_feed}→{n_total_feed}")
        stream_urls = [x[1] for x in calls_log if x[0] == "GET"]
        check("实际下载使用重新解析得到的最新直链（fresh2，非旧直链 stale1）", len(stream_urls) == 1 and "fresh2" in stream_urls[0], str(stream_urls))
        check("生成 1 个 mp4 文件且内容/大小正确", len(files) == 1 and files[0].suffix == ".mp4" and files[0].stat().st_size == 4000 and files[0].read_bytes()[:1] == b"V", str(files))
        check("文件名：非法字符被替换并带 _h264 后缀", files[0].name == "重新解析测试_标题_h264.mp4", files[0].name)
        check("track_cb / meta_cb 被调用", len(tracked) == 1 and tracked[0] == files[0] and len(metas) == 1)
        check("进度回调最终到达 100%", prog and prog[-1][0] == prog[-1][1] == 4000 and prog[-1][3] == files[0].name, str(prog[-1] if prog else None))
        check("成功后无残留 .part", not any(p.suffix == ".part" for p in out.iterdir()), str(list(out.iterdir())))
        dh = [x[2] for x in calls_log if x[0] == "GET"][0]
        check("下载请求头：Chrome UA + Referer https://channels.weixin.qq.com/", "Chrome/" in dh.get("User-Agent", "") and dh.get("Referer") == "https://channels.weixin.qq.com/", str(dh))
        check("下载请求头不携带元宝 Cookie", "Cookie" not in dh, str(dh.keys()))
        # 默认档位（未指定 quality_id）→ h264 优先
        out2 = Path(tempfile.mkdtemp(prefix="sph_dl2_"))
        files2 = sph.download_share(SHARE_URL, options={}, dl_dir=out2, cookie="hy_user=u")
        check("未指定档位默认 h264（best）", files2[0].name.endswith("_h264.mp4"), files2[0].name)
        # 指定 default → 无后缀
        out3 = Path(tempfile.mkdtemp(prefix="sph_dl3_"))
        files3 = sph.download_share(SHARE_URL, options={"quality_id": "default"}, dl_dir=out3, cookie="hy_user=u")
        check("指定 default 档位文件名无后缀", files3[0].name == "重新解析测试_标题.mp4", files3[0].name)
        # 同名文件去重
        files4 = sph.download_share(SHARE_URL, options={"quality_id": "default"}, dl_dir=out3, cookie="hy_user=u")
        check("同名文件自动加 (1) 后缀不覆盖", files4[0].name == "重新解析测试_标题 (1).mp4" and files3[0].exists(), files4[0].name)
        # 取消：stop_cb 首次调用返回 True → cancelled 且清理 .part
        out4 = Path(tempfile.mkdtemp(prefix="sph_dl4_"))
        try:
            sph.download_share(SHARE_URL, options={"quality_id": "h264"}, dl_dir=out4, cookie="hy_user=u", stop_cb=lambda: True)
            check("stop_cb → cancelled", False)
        except sph.SphAdapterError as e:
            check("stop_cb → cancelled 且无残留文件/.part", e.code == "cancelled" and list(out4.iterdir()) == [], f"[{e.code}] {list(out4.iterdir())}")
    finally:
        sph._new_client = orig_new
        sph.probe = orig_probe

    # 流中断：iter_bytes 中途抛 TransportError → network 且 .part 清理
    import httpx as _real_httpx

    class _BrokenResp(_DL_Resp):
        def iter_bytes(self, n=65536):
            yield b"A" * 100
            raise _real_httpx.TransportError("connection reset")

    def handler_b(method, url, headers, body, timeout):
        if "api/weixin/get_parse_result" in url:
            return _DL_Resp(200, {"code": 0, "data": {"wx_export_id": "E", "playable_url": "https://channels.weixin.qq.com/finder-preview/pages/feed?token=T&eid=E"}})
        if "finder-preview/api/feed/get_feed_info" in url:
            return _DL_Resp(200, {"errCode": 0, "data": {"feedInfo": {"title": "中断测试", "objectDesc": {"media": [{"videoUrl": "https://cdn.example.com/v/a.mp4"}]}}}})
        return _BrokenResp(200, None, headers={"content-length": "4000"})

    state_b, RespB, ClientB = _make_mock(handler_b)
    _DL_Resp = RespB
    sph._new_client = lambda timeout=None: ClientB()
    try:
        out5 = Path(tempfile.mkdtemp(prefix="sph_dl5_"))
        try:
            sph.download_share(SHARE_URL, options={}, dl_dir=out5, cookie="c=1")
            check("下载中断 → network", False)
        except sph.SphAdapterError as e:
            check("下载中断 → network 且 .part 被清理", e.code == "network" and list(out5.iterdir()) == [], f"[{e.code}] {list(out5.iterdir())}")
    finally:
        sph._new_client = orig_new
    # 流 404 → expired
    state, Client = _handler_factory(stream_status=404)
    sph._new_client = lambda timeout=None: Client()
    try:
        out6 = Path(tempfile.mkdtemp(prefix="sph_dl6_"))
        try:
            sph.download_share(SHARE_URL, options={}, dl_dir=out6, cookie="c=1")
            check("直链 404 → expired", False)
        except sph.SphAdapterError as e:
            check("直链 404 → expired 且无残留", e.code == "expired" and list(out6.iterdir()) == [], f"[{e.code}] {e.message}")
    finally:
        sph._new_client = orig_new


def test_filename_sanitize():
    print("== 文件名清理与长度 ==")
    from app.adapters import sph

    n1 = sph._unique_path(Path(tempfile.mkdtemp(prefix="sph_fn_")), 'a/b\\c:d*e?"f<g>h|i.mp4').name
    check("非法路径/保留字符被清理", not any(ch in n1 for ch in '/\\:*?"<>|'), n1)
    long_name = "长" * 300
    p2 = sph._unique_path(Path(tempfile.mkdtemp(prefix="sph_fn2_")), long_name)
    check("超长标题被截断（长度受限）", len(p2.name) <= 160 and p2.name.endswith(".mp4") and len(p2.name) > 10, f"len={len(p2.name)}")
    p3 = sph._unique_path(Path(tempfile.mkdtemp(prefix="sph_fn3_")), "..")
    check("文件名 . 不产生路径穿越且强制 .mp4", p3.name.endswith(".mp4") and ".." not in p3.name, p3.name)


# ---------------- 3. 路由与调度器（独立临时库） ----------------
class _override_get_db:
    def __init__(self, SL):
        self.SL = SL

    def __enter__(self):
        from app.deps import get_db
        from app.main import app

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
        from app.deps import get_db
        from app.main import app

        if self.orig is not None:
            app.dependency_overrides[get_db] = self.orig
        else:
            app.dependency_overrides.pop(get_db, None)
        return False


def _make_env(prefix="sph_api_"):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app import scheduler as sch
    from app.models import Base, Role, User
    from app.security import hash_password

    td = tempfile.TemporaryDirectory()
    root = Path(td.name) / "downloads"
    root.mkdir(parents=True)
    eng = create_engine(f"sqlite:///{Path(td.name) / 't.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    SL = sessionmaker(bind=eng, expire_on_commit=False, autoflush=False)
    with SL() as db:
        ra = Role(code="super_admin", name="超管")
        ru = Role(code="user", name="普通用户")
        db.add_all([ra, ru])
        db.flush()
        admin = User(username=f"{prefix}admin", password_hash=hash_password("Admin@12345"), role_id=ra.id)
        u1 = User(username=f"{prefix}u1", password_hash=hash_password("User1@12345"), role_id=ru.id)
        u2 = User(username=f"{prefix}u2", password_hash=hash_password("User2@12345"), role_id=ru.id)
        db.add_all([admin, u1, u2])
        db.commit()
        ids = {"admin": admin.id, "u1": u1.id, "u2": u2.id}
    return td, root, eng, SL, ids


def _login(client, username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    d = r.json().get("data") or {}
    tok = d.get("token") or ""
    return {"X-Auth-Token": tok} if tok else {}


def test_api_and_scheduler_and_isolation():
    print("== /api/parse/sph、/api/parse/confirm、设置 Cookie、任务编排、隔离与 no-store ==")
    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from app import cookie_store as cs
    from app import scheduler as sch
    from app.adapters import sph
    from app.main import app
    from app.models import FileItem, Notification, ParseRecord, Role, Setting, Task, TaskFile, User
    from app.services import write_op_log

    td, root, eng, SL, ids = _make_env()
    from app import deps as _deps
    from app import services as _services
    from app.routers import settings as _settings_router

    orig_sl = sch.SessionLocal
    orig_deps_sl = _deps.SessionLocal
    orig_services_sl = _services.SessionLocal
    orig_settings_sl = _settings_router.SessionLocal
    orig_cs_session = cs._session
    orig_sph_probe = sph.probe
    orig_sph_dl = sph.download_share
    orig_sph_full = sph._probe_full
    orig_new_client = sph._new_client
    sch.SessionLocal = SL
    _deps.SessionLocal = SL
    _services.SessionLocal = SL
    _settings_router.SessionLocal = SL
    cs._session = lambda factory=None: SL()
    try:
        # 全局设置写入临时下载目录
        with SL() as db:
            db.add(Setting(key="global", value=json.dumps({"download_root": str(root), "max_concurrent": 2, "speed_limit_per_task": 0, "retention_days": 30})))
            db.commit()
        client = TestClient(app)
        h_admin = _login(client, "sph_api_admin", "Admin@12345")
        h_u1 = _login(client, "sph_api_u1", "User1@12345")
        h_u2 = _login(client, "sph_api_u2", "User2@12345")
        check("三个账号均登录成功", bool(h_admin) and bool(h_u1) and bool(h_u2))

        # ---- 普通用户保存/查看/清除个人视频号 Cookie ----
        SECRET = "hy_user=secret_user1; hy_token=TOP_SECRET_TOKEN_123"
        r = client.put("/api/settings", json={"wechat_cookie": SECRET}, headers=h_u1)
        check("普通用户可保存个人视频号 Cookie", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
        r = client.get("/api/settings", headers=h_u1)
        s1 = r.json().get("data", {})
        check("设置返回 wechat 脱敏状态（has=True, source=user, 不含明文）", s1.get("has_wechat_cookie") is True and s1.get("effective_wechat_cookie_source") == "user" and s1.get("wechat_cookie_masked") and "TOP_SECRET_TOKEN_123" not in json.dumps(s1), str({k: v for k, v in s1.items() if "wechat" in k}))
        # 加密落盘校验（settings.cookies 值不是明文且可解密）
        with SL() as db:
            obj = db.get(Setting, "cookies")
            raw_cookies = obj.value if obj else ""
            check("Cookie 不以明文入库（数据库值为 Fernet 密文）", SECRET not in raw_cookies and "TOP_SECRET_TOKEN_123" not in raw_cookies and f"wechat:{ids['u1']}" in raw_cookies)
            dec = json.loads(raw_cookies).get(f"wechat:{ids['u1']}", "")
            check("数据库中保存的是加密串而非明文", dec != SECRET and dec.startswith("gAAAA"))
        # 其他用户看不到 u1 的 Cookie
        s2 = client.get("/api/settings", headers=h_u2).json().get("data", {})
        check("其他用户的设置不含 u1 的 Cookie", s2.get("has_wechat_cookie") is False and s2.get("wechat_cookie_masked") in ("", None) and s2.get("effective_wechat_cookie_source") == "none", str({k: v for k, v in s2.items() if "wechat" in k}))
        # 普通用户修改全局设置 → 403
        r = client.put("/api/settings", json={"max_concurrent": 9}, headers=h_u1)
        check("普通用户修改全局设置 → 403", r.status_code == 403, str(r.status_code))
        # 普通用户设置平台共享（含视频号共享字段）→ 403
        r = client.put("/api/settings", json={"douyin_cookie_shared": "x=1"}, headers=h_u1)
        check("普通用户修改平台共享 Cookie → 403", r.status_code == 403, str(r.status_code))
        # 操作日志不含 Cookie 明文
        r = client.get("/api/logs/ops?module=settings&page_size=50", headers=h_u1)
        check("操作日志不含 Cookie 明文", r.status_code == 200 and "TOP_SECRET_TOKEN_123" not in r.text and SECRET not in r.text)

        # ---- /api/parse/sph：mock 适配器 ----
        calls = {"probe": 0, "cookie": None}

        def fake_probe(url, cookie=None, *a, **kw):
            calls["probe"] += 1
            calls["cookie"] = cookie
            if "bad" in url:
                raise sph.SphAdapterError("api_changed", "元宝解析接口返回异常状态 HTTP 500")
            if cookie is None:
                raise sph.SphAdapterError("auth_required", sph.AUTH_MSG)
            return {
                "source_type": "sph",
                "title": "API测试视频号",
                "description": "描述",
                "uploader": "作者A",
                "author_uid": "uidA",
                "cover": "https://cdn.example.com/c.jpg",
                "duration": 10,
                "duration_str": "00:10",
                "width": 1080,
                "height": 1920,
                "qualities": [{"id": "h264", "label": "H.264（默认优先）", "codec": "h264", "size": 0, "best": True, "note": ""}, {"id": "default", "label": "默认清晰度", "codec": "default", "size": 0, "best": False, "note": ""}],
                "share_url": url,
                "expires_note": "视频直链有时效",
            }

        sph.probe = fake_probe
        # 未配置 Cookie 的 u2 → 凭证错误（原文）
        r = client.post("/api/parse/sph", json={"url": _share_text()}, headers=h_u2)
        check("u2 未配置 Cookie → /api/parse/sph 400 且含明确凭证文案", r.status_code == 400 and "视频号解析凭证缺失或已失效，请在设置中更新元宝 Cookie" in r.text and "[auth_required]" in r.text, f"{r.status_code} {r.text[:200]}")
        # u1 已配置 → 解密后的 Cookie 传给适配器
        r = client.post("/api/parse/sph", json={"url": _share_text()}, headers=h_u1)
        check("u1 配置 Cookie 后解析成功 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
        body = r.json().get("data", {})
        check("响应含 has_cookie/cookie_source/url=规范化", body.get("has_cookie") is True and body.get("cookie_source") == "user" and body.get("url") == SHARE_URL, str({k: body.get(k) for k in ("has_cookie", "cookie_source", "url")}))
        check("适配器收到的是解密后的个人 Cookie", calls["cookie"] == SECRET, str(calls["cookie"])[:30])
        check("解析结果不含视频直链", "cdn.example.com/v/" not in r.text)
        # 适配器 api_changed → 400
        r = client.post("/api/parse/sph", json={"url": "https://weixin.qq.com/sph/bad1"}, headers=h_u1)
        check("适配器 api_changed → HTTP 400 含 [api_changed]", r.status_code == 400 and "[api_changed]" in r.text, f"{r.status_code} {r.text[:200]}")
        # 缺 url → 400；非法域名不请求适配器
        r = client.post("/api/parse/sph", json={}, headers=h_u1)
        check("缺 url → 400", r.status_code == 400)
        calls["probe"] = 0
        r = client.post("/api/parse/sph", json={"url": "https://evil.com/sph/x"}, headers=h_u1)
        check("非法域名被拒绝且未调用适配器（不把任意 URL 当分享链接）", r.status_code == 400 and calls["probe"] == 0, f"{r.status_code} {r.text[:200]}")
        # 写入 ParseRecord（归属 u1）
        with SL() as db:
            recs = db.scalars(select(ParseRecord).where(ParseRecord.source_type == "sph").order_by(ParseRecord.created_at)).all()
            check("解析成功写入 ParseRecord(sph, created_by=u1)", len(recs) >= 1 and all(x.created_by == ids["u1"] for x in recs), str([(x.created_by, x.raw_input) for x in recs]))

        # ---- /api/parse/confirm 创建 sph 任务 ----
        r = client.post(
            "/api/parse/confirm",
            json=[
                {
                    "source_type": "sph",
                    "source_url": _share_text() + "！",  # 分享文案 + 尾部标点 → 后端规范化
                    "title": "API测试视频号",
                    "options": {"share_url": _share_text(), "quality_id": "h264", "quality_label": "H.264（默认优先）", "video_url": "https://cdn.example.com/v/old.mp4", "token": "T", "eid": "E"},
                },
                {"source_type": "sph", "source_url": "https://evil.com/sph/x", "title": "bad", "options": {}},
            ],
            headers=h_u1,
        )
        cr = r.json().get("data", {})
        check("confirm 创建 1 个视频号任务、非法链接被跳过", r.status_code == 200 and len(cr.get("created") or []) == 1 and len(cr.get("skipped") or []) == 1, str(cr)[:300])
        tid = cr["created"][0]["id"]
        with SL() as db:
            t = db.get(Task, tid)
            check("任务 source_type=sph、source_url 已规范化、created_by=u1", t is not None and t.source_type == "sph" and t.source_url == SHARE_URL and t.created_by == ids["u1"], f"{t.source_type if t else None} {t.source_url if t else None}")
            opts = t.options or {}
            check("options 保存 share_url 与 quality_id", opts.get("share_url") == SHARE_URL and opts.get("quality_id") == "h264", str(opts))
            check("options 不保存视频直链/临时凭证（video_url/token/eid 已剔除）", "video_url" not in opts and "playable_url" not in opts and "token" not in opts and "eid" not in opts, str(opts))
        # 重复创建（同链接进行中）→ skipped；不同用户不受影响
        r2 = client.post("/api/parse/confirm", json=[{"source_type": "sph", "source_url": SHARE_URL, "title": "dup", "options": {"quality_id": "default"}}], headers=h_u1)
        check("同用户同链接进行中任务 → 跳过", len(r2.json().get("data", {}).get("skipped") or []) == 1 and len(r2.json().get("data", {}).get("created") or []) == 0, r2.text[:200])
        r3 = client.post("/api/parse/confirm", json=[{"source_type": "sph", "source_url": SHARE_URL, "title": "other user", "options": {"quality_id": "default"}}], headers=h_u2)
        check("其他用户可创建自己的同链接任务（互不干扰且不泄露他人任务号）", len(r3.json().get("data", {}).get("created") or []) == 1, r3.text[:200])
        tid_u2 = r3.json()["data"]["created"][0]["id"]

        # ---- 调度器：_run_sph_task 完成路径（mock download_share 真实落盘） ----
        dl_called = {}

        def fake_dl(url, options=None, dl_dir=None, cookie=None, progress_cb=None, stop_cb=None, speed_limit_kbps=0, track_cb=None, meta_cb=None):
            dl_called.update({"url": url, "cookie": cookie, "options": dict(options or {})})
            dl_dir.mkdir(parents=True, exist_ok=True)
            dest = dl_dir / "API测试视频号_h264.mp4"
            if track_cb:
                track_cb(dest)
            if meta_cb:
                meta_cb({"export_id": "EXP1", "qualities": [{"id": "h264", "label": "H.264（默认优先）", "size": 2048, "best": True}]})
            dest.write_bytes(b"V" * 2048)
            if progress_cb:
                progress_cb(2048, 2048, 100.0, dest.name)
            return [dest]

        sph.download_share = fake_dl
        run_id = uuid.uuid4().hex
        with sch._tasks_lock:
            sch._running[tid] = {"thread": None, "alive": True, "run_id": run_id, "files": []}
        sch._run_task(tid, run_id)
        with SL() as db:
            t = db.get(Task, tid)
            check("视频号任务完成（completed, progress=100）", t.status == "completed" and t.progress == 100, f"{t.status} {t.progress}")
            check("任务文件名/大小回填", t.file_name == "API测试视频号_h264.mp4" and int(t.total_size) == 2048 and int(t.downloaded_size) == 2048, f"{t.file_name} {t.total_size} {t.downloaded_size}")
            fis = db.scalars(select(FileItem).where(FileItem.task_id == tid)).all()
            check("文件库登记（sph 子目录 + source_type=sph + 归属 u1）", len(fis) == 1 and fis[0].rel_path == "sph/API测试视频号_h264.mp4" and fis[0].source_type == "sph" and fis[0].created_by == ids["u1"] and (root / fis[0].rel_path).is_file(), str([(x.rel_path, x.source_type) for x in fis]))
            tfs = db.scalars(select(TaskFile).where(TaskFile.task_id == tid)).all()
            check("per-file 标记 completed", len(tfs) == 1 and tfs[0].status == "completed")
            notes = db.scalars(select(Notification).where(Notification.user_id == ids["u1"])).all()
            check("完成通知已发送（任务完成）", any(n.title == "任务完成" and "下载完成" in (n.content or "") for n in notes), str([n.title for n in notes]))
            check("调度器传给适配器的是 u1 解密后的 Cookie 与分享链接", dl_called.get("cookie") == SECRET and dl_called.get("url") == SHARE_URL, str(dl_called.get("url")))
        # ---- 调度器：失败路径（缺/过期 Cookie） ----
        with SL() as db:
            # u2 无个人 Cookie（也未配置平台共享）→ 调度器 resolve_cookie 返回 None → 真实 download_share 前置检查抛 auth_required
            tb = Task(id="T-sphtest-fail", task_no="sphtestfail", source_type="sph", source_url="https://weixin.qq.com/sph/failcase", title="凭证失败测试", status="queued", options={"quality_id": "h264"}, created_by=ids["u2"])
            db.add(tb)
            db.commit()
        sph.download_share = orig_sph_dl  # 恢复真实 download_share：缺 Cookie 时在发任何网络请求前即报错
        run_id = uuid.uuid4().hex
        with sch._tasks_lock:
            sch._running[tb.id] = {"thread": None, "alive": True, "run_id": run_id, "files": []}
        sch._run_task(tb.id, run_id)
        with SL() as db:
            tb = db.get(Task, tb.id)
            check("缺凭证 → 任务 failed 且错误含 [auth_required] 与规格文案", tb.status == "failed" and "[auth_required]" in (tb.error or "") and "视频号解析凭证缺失或已失效，请在设置中更新元宝 Cookie" in (tb.error or ""), f"{tb.status} {tb.error}")
            notes = db.scalars(select(Notification).where(Notification.user_id == ids["u2"])).all()
            check("失败通知发送（视频号任务下载失败）", any("视频号任务下载失败" in n.title for n in notes), str([n.title for n in notes]))
            check("失败时无产物登记", len(db.scalars(select(FileItem).where(FileItem.task_id == tb.id)).all()) == 0)
        # ---- 取消清理：sph 目录 tracked 文件与 .part 被清理，不误删其他文件 ----
        sph_dir = root / "sph"
        sph_dir.mkdir(exist_ok=True)
        keep = sph_dir / "other_keep.mp4"
        keep.write_bytes(b"keep")
        cancel_me = sph_dir / "cancel_me.mp4"
        cancel_me.write_bytes(b"x")
        cancel_part = sph_dir / "cancel_me.mp4.part"
        cancel_part.write_bytes(b"p")
        with SL() as db:
            tc = Task(id="T-sphtest-c", task_no="sphtestc", source_type="sph", source_url="https://weixin.qq.com/sph/cancel", title="取消测试", status="downloading", options={}, created_by=ids["u1"], created_at=dt.datetime.now(dt.timezone.utc))
            db.add(tc)
            db.commit()
            tc_id = tc.id
            with sch._tasks_lock:
                sch._running[tc_id] = {"thread": None, "alive": True, "run_id": "x", "files": [cancel_me, cancel_part]}
        removed = sch.cancel_task(tc_id)
        with SL() as db:
            tc = db.get(Task, tc_id)
            check("取消任务状态 cancelled", tc.status == "cancelled", tc.status)
            check("取消清理 sph tracked 文件与 .part（不误删其他文件）", not cancel_me.exists() and not cancel_part.exists() and keep.exists(), f"removed={removed} keep={keep.exists()}")
        # ---- 自愈：删除文件库记录后补登记 sph 产物 ----
        with SL() as db:
            for f in db.scalars(select(FileItem).where(FileItem.task_id == tid)).all():
                db.delete(f)
            db.commit()
        healed = sch._self_heal_bilibili_files()
        with SL() as db:
            f1b = db.scalars(select(FileItem).where(FileItem.task_id == tid)).all()
            check("启动自愈补登记视频号已完成任务产物", healed >= 1 and len(f1b) == 1 and f1b[0].source_type == "sph", f"healed={healed} files={[(x.name, x.source_type) for x in f1b]}")

        # ---- 解析历史隔离：管理员/普通用户互不可见 + no-store 头 ----
        # 管理员写一条解析记录，u2 写一条，u1 已有 sph 记录
        admin_only_link = "https://weixin.qq.com/sph/adminOnly777"
        u2_only_link = "https://weixin.qq.com/sph/u2Only888"
        with SL() as db:
            db.add(ParseRecord(source_type="sph", raw_input=admin_only_link, links_found=1, links_valid=1, result="{}", created_by=ids["admin"]))
            db.add(ParseRecord(source_type="sph", raw_input=u2_only_link, links_found=1, links_valid=1, result="{}", created_by=ids["u2"]))
            db.commit()
        r_a = client.get("/api/parse/history", headers=h_admin)
        r_1 = client.get("/api/parse/history", headers=h_u1)
        r_2 = client.get("/api/parse/history", headers=h_u2)
        check("/api/parse/history 响应带 Cache-Control: no-store（禁止边缘/浏览器缓存用户态响应）", "no-store" in (r_1.headers.get("cache-control") or "") and "no-cache" in (r_1.headers.get("cache-control") or "") and "private" in (r_1.headers.get("cache-control") or ""), str(r_1.headers.get("cache-control")))
        check("/api/parse/history Vary 含鉴权头", all(k in (r_1.headers.get("vary") or "") for k in ("X-Auth-Token", "Authorization", "Cookie")), str(r_1.headers.get("vary")))
        txt_a, txt_1, txt_2 = r_a.text, r_1.text, r_2.text
        check("管理员历史仅显示本人记录（含自己的链接、不含 u2 的）", admin_only_link in txt_a and u2_only_link not in txt_a, "admin history")
        check("普通用户 u1 看不到管理员的解析记录", admin_only_link not in txt_1 and "adminOnly777" not in txt_1)
        check("普通用户 u1 看不到 u2 的解析记录", u2_only_link not in txt_1 and "u2Only888" not in txt_1)
        check("普通用户 u2 看不到管理员记录", admin_only_link not in txt_2 and "adminOnly777" not in txt_2)
        check("普通用户 u1 能看到自己的 sph 记录", SHARE_URL in txt_1)
        # 其他列表接口同样隔离
        r1 = client.get("/api/logs/parses?page_size=100", headers=h_u1)
        check("/api/logs/parses 普通用户仅本人记录（不含管理员/他人）", r1.status_code == 200 and admin_only_link not in r1.text and u2_only_link not in r1.text, str(r1.status_code))
        r1e = client.get("/api/export/parses?fmt=csv", headers=h_u1)
        check("/api/export/parses 导出不含管理员/他人记录", r1e.status_code == 200 and admin_only_link not in r1e.text and u2_only_link not in r1e.text)
        r1d = client.get("/api/dashboard", headers=h_u1)
        check("/api/dashboard 最近解析不含管理员/他人记录", r1d.status_code == 200 and admin_only_link not in r1d.text and u2_only_link not in r1d.text)
        check("/api 其他响应同样带 no-store（如 /api/dashboard）", "no-store" in (r1d.headers.get("cache-control") or ""), str(r1d.headers.get("cache-control")))

        # ---- 清除个人视频号 Cookie ----
        r = client.delete("/api/settings/cookie/wechat", headers=h_u1)
        check("普通用户可清除自己的视频号 Cookie", r.status_code == 200 and r.json().get("msg") == "Cookie 已清除", r.text[:200])
        s1b = client.get("/api/settings", headers=h_u1).json().get("data", {})
        check("清除后 has_wechat_cookie=False 且来源 none", s1b.get("has_wechat_cookie") is False and s1b.get("effective_wechat_cookie_source") == "none", str({k: v for k, v in s1b.items() if "wechat" in k}))
        r = client.delete("/api/settings/cookie/unknown", headers=h_u1)
        check("不支持的 Cookie 类型 → 400", r.status_code == 400)
        # 用户只能清除自己的：u2 调清除不影响 u1（先为 u1 再存一次）
        client.put("/api/settings", json={"wechat_cookie": "hy_user=again"}, headers=h_u1)
        client.delete("/api/settings/cookie/wechat", headers=h_u2)
        s1c = client.get("/api/settings", headers=h_u1).json().get("data", {})
        check("u2 清除 Cookie 不影响 u1 的个人 Cookie", s1c.get("has_wechat_cookie") is True, str({k: v for k, v in s1c.items() if "wechat" in k}))

        # ---- 平台共享视频号 Cookie：管理员共享 → 普通用户未配个人 Cookie 默认使用 ----
        SHARED_WX = "hy_user=shared_wechat_admin; hy_token=SHARED_WX_TOKEN_999"
        r = client.put("/api/settings", json={"wechat_cookie_shared": SHARED_WX, "share_cookie_kinds": {"wechat": True}}, headers=h_admin)
        check("超管保存视频号共享 Cookie 并开启共享", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
        s_u2 = client.get("/api/settings", headers=h_u2).json().get("data", {})
        check("设置接口返回 has_wechat_cookie_shared 且不下发明文",
              s_u2.get("has_wechat_cookie_shared") is True and SHARED_WX not in json.dumps(s_u2) and "SHARED_WX_TOKEN_999" not in json.dumps(s_u2))
        check("u2 未配置个人 Cookie 时 effective wechat=shared",
              s_u2.get("effective_wechat_cookie_source") == "shared" and s_u2.get("has_wechat_cookie") is False,
              str({k: v for k, v in s_u2.items() if "wechat" in k}))
        calls["cookie"] = None
        r = client.post("/api/parse/sph", json={"url": _share_text()}, headers=h_u2)
        check("u2 通过平台共享视频号 Cookie 解析成功 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
        bd = r.json().get("data", {})
        check("u2 解析响应 cookie_source=shared 且 has_cookie=True", bd.get("cookie_source") == "shared" and bd.get("has_cookie") is True, str({k: bd.get(k) for k in ("cookie_source", "has_cookie")}))
        check("适配器收到的是解密后的平台共享 Cookie", calls["cookie"] == SHARED_WX, str(calls["cookie"])[:30])
        # 个人 Cookie 优先：u1 已配个人 Cookie → 仍 user
        calls["cookie"] = None
        r = client.post("/api/parse/sph", json={"url": _share_text()}, headers=h_u1)
        check("u1 个人 Cookie 优先于平台共享（user）", r.status_code == 200 and r.json()["data"].get("cookie_source") == "user" and calls["cookie"] == "hy_user=again", str(calls["cookie"])[:30])
        # 逐平台关闭视频号共享 → u2 不再获得共享，解析 400 凭证错误
        r = client.put("/api/settings", json={"share_cookie_kinds": {"wechat": False}}, headers=h_admin)
        check("超管单独关闭视频号共享", r.status_code == 200)
        s_u2b = client.get("/api/settings", headers=h_u2).json().get("data", {})
        check("关闭视频号共享后 u2 effective wechat=none（共享 Cookie 仍在但不对普通用户生效）",
              s_u2b.get("effective_wechat_cookie_source") == "none" and s_u2b.get("has_wechat_cookie_shared") is True,
              str({k: v for k, v in s_u2b.items() if "wechat" in k}))
        r = client.post("/api/parse/sph", json={"url": _share_text()}, headers=h_u2)
        check("关闭视频号共享后 u2 解析 → 400 凭证错误", r.status_code == 400 and "[auth_required]" in r.text, f"{r.status_code} {r.text[:200]}")
        # 管理员本人仍可用共享 Cookie 解析
        calls["cookie"] = None
        r = client.post("/api/parse/sph", json={"url": _share_text()}, headers=h_admin)
        check("管理员本人不受平台共享开关影响（可用自己配置的共享 Cookie）", r.status_code == 200 and calls["cookie"] == SHARED_WX, f"{r.status_code} {str(calls['cookie'])[:30]}")
        # 重新开启视频号共享 → u2 恢复
        client.put("/api/settings", json={"share_cookie_kinds": {"wechat": True}}, headers=h_admin)
        calls["cookie"] = None
        r = client.post("/api/parse/sph", json={"url": _share_text()}, headers=h_u2)
        check("重新开启视频号共享后 u2 恢复解析成功（shared）", r.status_code == 200 and calls["cookie"] == SHARED_WX, f"{r.status_code}")
        # 普通用户不能修改视频号共享 / 平台开关 / 清除共享
        r = client.put("/api/settings", json={"wechat_cookie_shared": "x=1"}, headers=h_u2)
        check("普通用户写视频号共享 Cookie → 403", r.status_code == 403, str(r.status_code))
        r = client.put("/api/settings", json={"share_cookie_kinds": {"wechat": False}}, headers=h_u2)
        check("普通用户改平台共享开关 → 403", r.status_code == 403, str(r.status_code))
        r = client.put("/api/settings", json={"clear_cookie_shared": ["wechat"]}, headers=h_u2)
        check("普通用户清除平台共享 Cookie → 403", r.status_code == 403, str(r.status_code))
        # 清除共享 Cookie 后查询
        r = client.put("/api/settings", json={"clear_cookie_shared": ["wechat"]}, headers=h_admin)
        check("超管清除视频号共享 Cookie 成功", r.status_code == 200, str(r.status_code))
        s_u2c = client.get("/api/settings", headers=h_u2).json().get("data", {})
        check("清除后 has_wechat_cookie_shared=False 且 u2 来源 none",
              s_u2c.get("has_wechat_cookie_shared") is False and s_u2c.get("effective_wechat_cookie_source") == "none",
              str({k: v for k, v in s_u2c.items() if "wechat" in k}))
    finally:
        sch.SessionLocal = orig_sl
        _deps.SessionLocal = orig_deps_sl
        _services.SessionLocal = orig_services_sl
        _settings_router.SessionLocal = orig_settings_sl
        cs._session = orig_cs_session
        sph.probe = orig_sph_probe
        sph.download_share = orig_sph_dl
        sph._new_client = orig_new_client
        eng.dispose()
        td.cleanup()


def test_feed_201_author_album_and_fallback():
    print("== feed HTTP 201 / data.authorInfo 作者 / 图集 / 匿名兜底 ==")
    from app.adapters import sph

    # A) 线上实测结构：HTTP 201 + data.authorInfo（昵称在 authorInfo，feedInfo 无 contact）+ objectDesc.media 授权响应
    fi = {
        "description": "评上院士我能适应吗#博士#吉他弹唱",
        "coverUrl": "https://cdn.example.com/cover_feed.jpg",
        "picInfo": [],
        "objectDesc": {
            "description": "评上院士我能适应吗#博士#吉他弹唱",
            "media": [
                {
                    "h264VideoInfo": {"videoUrl": "https://cdn.example.com/v/h264.mp4?sign=1"},
                    "videoUrl": "https://cdn.example.com/v/default.mp4?sign=1",
                    "duration": 187,
                    "videoWidth": 1080,
                    "videoHeight": 1920,
                }
            ],
        },
    }
    payload201 = {"errCode": 0, "errMsg": "", "data": {"authorInfo": {"nickname": "请叫我仁博", "headImgUrl": "https://wx.qlogo.cn/x"}, "feedInfo": fi, "sceneInfo": {}}}
    state, Client = _handler_factory(feed_payload=payload201, feed_status=201)
    orig = _with_client(Client)
    try:
        d = sph.probe(SHARE_URL, cookie="hy_user=x; hy_token=y")
        check("feed HTTP 201 视为成功并解析出清晰度", [q["id"] for q in d["qualities"]] == ["h264", "default"], str([q["id"] for q in d["qualities"]]))
        check("作者从 data.authorInfo.nickname 提取（feedInfo 无 contact）", d["uploader"] == "请叫我仁博", d["uploader"])
        check("封面回退到 feedInfo.coverUrl", d["cover"] == "https://cdn.example.com/cover_feed.jpg", d["cover"])
        check("描述/时长/宽高正常", d["description"].startswith("评上院士") and d["duration"] == 187 and d["duration_str"] == "03:07" and d["width"] == 1080 and d["height"] == 1920, str({k: d.get(k) for k in ("description", "duration", "duration_str", "width", "height")}))
        check("probe 不返回直链（authorInfo 响应）", "cdn.example.com/v/" not in json.dumps(d), json.dumps(d, ensure_ascii=False)[:200])
    finally:
        sph._new_client = orig

    # B) feed HTTP 200 仍兼容（旧 mock 用例）
    state, Client = _handler_factory(feed_payload={"errCode": 0, "data": {"feedInfo": _ok_feed()[0]}}, feed_status=200)
    orig = _with_client(Client)
    try:
        d = sph.probe(SHARE_URL, cookie="c=1")
        check("feed HTTP 200 仍兼容成功", len(d["qualities"]) == 3 and d["uploader"] == "测试视频号作者", d["uploader"])
    finally:
        sph._new_client = orig

    # C) 图集（无视频直链但 picInfo 有图）→ unsupported（匿名兜底不适用）
    album_fi = {"description": "图集作品", "coverUrl": "https://cdn.example.com/album_cover.jpg", "picInfo": [{"url": "https://cdn.example.com/p1.jpg"}, {"url": "https://cdn.example.com/p2.jpg"}]}
    state, Client = _handler_factory(feed_payload={"errCode": 0, "data": {"authorInfo": {"nickname": "图集作者"}, "feedInfo": album_fi}}, feed_status=201)
    orig = _with_client(Client)
    try:
        try:
            sph.probe(SHARE_URL, cookie="c=1")
            check("图集内容 → unsupported", False)
        except sph.SphAdapterError as e:
            check("图集内容 → unsupported 且提示仅支持视频", e.code == "unsupported" and "图集" in e.message and "2" in e.message, f"[{e.code}] {e.message}")
    finally:
        sph._new_client = orig

    # D) feed 5xx（api_changed）→ 匿名兜底：只返回公开基础信息，qualities=[]，has_playable=False，auth_hint 非空
    anon_payload = {"errCode": 0, "errMsg": "", "data": {"authorInfo": {"nickname": "请叫我仁博"}, "feedInfo": {"description": "公开描述", "coverUrl": "https://cdn.example.com/anon_cover.jpg", "createtime": 1797337959}, "sceneInfo": {}}}
    state, Client = _handler_factory(feed_status=502, feed_payload={"msg": "bad gateway"}, anon_payload=anon_payload, anon_status=201)
    orig = _with_client(Client)
    try:
        d = sph.probe(SHARE_URL, cookie="c=1")
        check("feed 异常时匿名兜底返回公开基础信息", d["title"] == "公开描述" and d["uploader"] == "请叫我仁博" and d["cover"] == "https://cdn.example.com/anon_cover.jpg", str({k: d.get(k) for k in ("title", "uploader", "cover")}))
        check("匿名兜底 qualities=[]、has_playable=False 且带 auth_hint（不伪造可下载）", d["qualities"] == [] and d.get("has_playable") is False and "元宝" in (d.get("auth_hint") or ""), str({k: d.get(k) for k in ("qualities", "has_playable", "auth_hint")}))
        calls_anon = [c for c in state["calls"] if "get_feed_info" in c[1]]
        check("匿名兜底请求体为 baseReq.generalToken='' + shortUri（无 exportId）", len(calls_anon) == 2 and calls_anon[1][3] == {"baseReq": {"generalToken": ""}, "shortUri": "abcXYZ123"} and "Cookie" not in calls_anon[1][2], str(calls_anon[1][3]))
        check("匿名兜底不返回直链", "cdn.example.com" not in json.dumps(d.get("qualities")), json.dumps(d)[:120])
    finally:
        sph._new_client = orig

    # E) 凭证类错误（401/403）不做匿名兜底（直接 auth_required）
    state, Client = _handler_factory(feed_status=403, feed_payload={"errMsg": "forbidden"}, anon_payload=anon_payload)
    orig = _with_client(Client)
    try:
        try:
            sph.probe(SHARE_URL, cookie="c=1")
            check("feed 403 → auth_required（不走匿名兜底）", False)
        except sph.SphAdapterError as e:
            check("feed 403 → auth_required（不走匿名兜底）", e.code == "auth_required" and e.message == sph.AUTH_MSG, f"[{e.code}] {e.message}")
        check("feed 403 时未发起匿名兜底请求", len([c for c in state["calls"] if "get_feed_info" in c[1]]) == 1, str(len(state["calls"])))
    finally:
        sph._new_client = orig

    # F) 直链非法（localhost）→ api_changed，且不做匿名兜底
    bad_fi = {"title": "bad", "objectDesc": {"media": [{"videoUrl": "http://127.0.0.1/x.mp4"}]}}
    state, Client = _handler_factory(feed_info=bad_fi, anon_payload=anon_payload)
    orig = _with_client(Client)
    try:
        try:
            sph.probe(SHARE_URL, cookie="c=1")
            check("直链非法 → api_changed（不走匿名兜底）", False)
        except sph.SphAdapterError as e:
            check("直链非法 → api_changed（不走匿名兜底）", e.code == "api_changed", f"[{e.code}] {e.message}")
        check("直链非法时未发起匿名兜底请求", len([c for c in state["calls"] if "get_feed_info" in c[1]]) == 1)
    finally:
        sph._new_client = orig

    # G) 授权响应 feedInfo 无 media 且无 picInfo（可能 Cookie 失效/接口变更）→ 匿名兜底，不伪造可下载
    empty_fi = {"description": "只有描述", "coverUrl": "https://cdn.example.com/only_cover.jpg"}
    state, Client = _handler_factory(feed_payload={"errCode": 0, "data": {"authorInfo": {"nickname": "作者"}, "feedInfo": empty_fi}}, anon_payload=anon_payload, anon_status=201)
    orig = _with_client(Client)
    try:
        d = sph.probe(SHARE_URL, cookie="c=1")
        check("授权响应无媒体流 → 匿名兜底公开基础信息（qualities 空）", d["qualities"] == [] and d.get("has_playable") is False and d["title"] == "公开描述" and "元宝" in (d.get("auth_hint") or ""), str({k: d.get(k) for k in ("title", "qualities", "has_playable", "auth_hint")}))
    finally:
        sph._new_client = orig



def main():
    test_link_normalization()
    test_auth_and_missing_cookie()
    test_probe_success_and_feed_errors()
    test_feed_201_author_album_and_fallback()
    test_download_reparses_and_headers()
    test_filename_sanitize()
    test_api_and_scheduler_and_isolation()
    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    if FAILURES:
        print("失败项：")
        for f in FAILURES:
            print("  -", f)
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
