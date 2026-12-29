# 微信视频号适配器（纯 HTTP）：分享链接 → 元宝解析 → 官方 feed 预览接口 → 视频直链流式下载
#
# 适用范围（最小闭环）：
# - 仅处理「分享 → 复制链接」得到的公开分享链接，形如
#   https://weixin.qq.com/sph/<id>（常夹在分享文案中，例如
#   `@share-html#%E8%A7%86%E9%A2%91%E5%8F%B7%E8%A7%86%E9%A2%91:https://weixin.qq.com/sph/xxxx`）；
# - 仅允许 https://weixin.qq.com/sph/... 这一域名与路径模式，拒绝把任意 URL 当分享链接请求；
# - 不依赖本机微信客户端、系统代理、根证书或外部可执行程序；
# - 不做主页批量 / 合集 / 直播 / 私密视频，也不对视频流做 ISAAC 解密。
#
# 解析流程（两步，全部纯 HTTP）：
# 1) POST https://yuanbao.tencent.com/api/weixin/get_parse_result
#    JSON: {"type":"video_channel_url","url":"<分享链接>","scene":1}
#    携带用户保存的腾讯元宝登录 Cookie（settings.cookies["wechat:<uid>"]，Fernet 加密落盘）；
#    校验 data.wx_export_id 非空（仅作接口完整性校验），从 data.playable_url 的查询参数取
#    eid（即 feed 请求的 exportId）与 token（即 baseReq.generalToken）。
#    注意：exportId 必须用 playable_url 的 eid，不能用 wx_export_id——两者前缀相似但后半段不同，
#    用错时视频号预览接口返回 HTTP 201 + 空 feed + data.errMsg={"type":2,"title":"此内容暂时无法播放"}。
# 2) POST https://channels.weixin.qq.com/finder-preview/api/feed/get_feed_info
#    ?_rid=<unix秒hex-8位随机hex>&_pageUrl=https:%2F%2Fchannels.weixin.qq.com%2Ffinder-preview%2Fpages%2Ffeed
#    JSON: {"baseReq":{"generalToken": token}, "exportId": eid}
#    Referer 使用带 token/eid 的预览页地址；读取 data.feedInfo。
# 3) 视频直链按 h264VideoInfo.videoUrl → videoUrl → h265VideoInfo.videoUrl 顺序选取（默认优先 h264）。
#    直链有时效：probe() 仅用于预览且不向前端下发直链；download_share() 会在下载开始时重新解析拿最新直链。
#
# 错误约定：所有失败都抛 SphAdapterError(code, message)，不伪造成功。
#   code ∈ {auth_required, invalid, unsupported, api_changed, network, expired, cancelled}
from __future__ import annotations

import re
import secrets
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import httpx

from ..security import sanitize_filename

AUTH_MSG = "视频号解析凭证缺失或已失效，请在设置中更新元宝 Cookie"

CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
YUANBAO_PARSE_API = "https://yuanbao.tencent.com/api/weixin/get_parse_result"
FEED_INFO_API = "https://channels.weixin.qq.com/finder-preview/api/feed/get_feed_info"
FEED_PAGE_URL = "https://channels.weixin.qq.com/finder-preview/pages/feed"
FEED_PAGE_URL_ENCODED = "https%3A%2F%2Fchannels.weixin.qq.com%2Ffinder-preview%2Fpages%2Ffeed"
DOWNLOAD_REFERER = "https://channels.weixin.qq.com/"
ALLOWED_SPH_HOST = "weixin.qq.com"
SPH_PATH_PREFIX = "/sph/"

# 从分享文案中提取候选 URL（与 link_parser.URL_RE 同思路，排除括号/引号/中文标点）
_URL_RE = re.compile(r"https?://[^\s\"'<>（）()\[\]{}，。、；：！？【】《》]+", re.IGNORECASE)
# 尾部可能粘连的标点（中英文），逐个剥离
_TRAILING_PUNCT = ".,;:!?)]}>'\"，。；：！？、）】》」』”’"

# 清晰度优先级：默认优先 h264，其次默认直链，再次 h265
QUALITY_ORDER = ("h264", "default", "h265")
QUALITY_LABEL = {"h264": "H.264（默认优先）", "default": "默认清晰度", "h265": "H.265"}


class SphAdapterError(Exception):
    """状态化错误：code ∈ {auth_required, invalid, unsupported, api_changed, network, expired, cancelled}"""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


# ---------- 链接规范化与校验 ----------
def normalize_share_link(text: str) -> str:
    """从分享文案/链接中提取第一个合法的视频号分享链接并规范化（去尾部标点）。

    - 仅接受 https://weixin.qq.com/sph/<id>（要求 https，主机精确为 weixin.qq.com，路径以 /sph/ 开头且 id 非空）；
    - 不合法（无链接、非视频号、http、其他域名、其他路径）抛 SphAdapterError(invalid/unsupported)。
    - 这里只做纯语法校验，不发任何网络请求。
    """
    raw = str(text or "").strip()
    if not raw:
        raise SphAdapterError("invalid", "缺少分享链接")
    candidates = _URL_RE.findall(raw)
    if not candidates:
        # 允许直接粘贴不带 scheme 的 weixin.qq.com/sph/xxx 吗？不做猜测，要求完整 https 链接
        raise SphAdapterError("invalid", "未在内容中找到合法的视频号分享链接（需形如 https://weixin.qq.com/sph/xxxx）")
    first_specific_reason = ""
    for c in candidates:
        u = c.rstrip(_TRAILING_PUNCT)
        if not u:
            continue
        try:
            p = urlparse(u)
        except Exception:
            continue
        scheme = (p.scheme or "").lower()
        host = (p.hostname or "").lower()
        path = p.path or ""
        if host != ALLOWED_SPH_HOST:
            if not first_specific_reason:
                first_specific_reason = f"仅支持视频号分享链接（weixin.qq.com/sph/...），不支持域名：{host or '未知'}"
            continue
        if scheme != "https":
            raise SphAdapterError("unsupported", "仅支持 https 协议的微信视频号分享链接")
        if not path.startswith(SPH_PATH_PREFIX) or len(path) <= len(SPH_PATH_PREFIX):
            raise SphAdapterError("unsupported", "仅支持视频号分享链接（https://weixin.qq.com/sph/...）")
        sid = path[len(SPH_PATH_PREFIX):]
        # 分享 id 仅允许常见 URL 安全字符（避免路径穿越/控制字符）
        if not re.fullmatch(r"[A-Za-z0-9_\-%.~]+", sid):
            raise SphAdapterError("invalid", "视频号分享链接格式不合法")
        # 规范化：去掉查询串与片段，保留 https://weixin.qq.com/sph/<id>
        return f"https://{ALLOWED_SPH_HOST}{SPH_PATH_PREFIX}{sid}"
    raise SphAdapterError("invalid", first_specific_reason or "未找到合法的视频号分享链接")


def extract_sph_url(text: str) -> str | None:
    """供 link_parser 使用：文本中存在合法视频号链接时返回规范化链接，否则 None（不抛异常）。"""
    try:
        return normalize_share_link(text)
    except SphAdapterError:
        return None


def _check_direct_url(url: str) -> None:
    """校验第三方返回的视频直链：仅 http(s) 且非本机/内网字面地址（不做 DNS 解析，避免解析阶段额外网络依赖）。"""
    try:
        p = urlparse(url)
    except Exception:
        raise SphAdapterError("api_changed", "视频直链格式异常")
    if (p.scheme or "").lower() not in ("http", "https") or not p.hostname:
        raise SphAdapterError("api_changed", "视频直链格式异常")
    host = p.hostname.lower()
    if host in ("localhost",) or host.endswith(".local") or host.endswith(".internal"):
        raise SphAdapterError("api_changed", "视频直链指向非法地址")
    if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", host):
        raise SphAdapterError("api_changed", "视频直链指向非法地址")


# ---------- HTTP 辅助 ----------
def _ok_status(status: int) -> bool:
    """第三方接口成功状态：200 或 201（实测 channels get_feed_info 正常返回 HTTP 201 Created）。"""
    return status in (200, 201)


def _new_client(timeout: httpx.Timeout | None = None) -> httpx.Client:
    """统一的 httpx 客户端工厂（测试可 monkeypatch 本函数注入 MockTransport，不发真实请求）。"""
    return httpx.Client(timeout=timeout or httpx.Timeout(20.0, read=30.0), follow_redirects=True)


def _yuanbao_headers(cookie: str) -> dict:
    return {
        "User-Agent": CHROME_UA,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Content-Type": "application/json",
        "Origin": "https://yuanbao.tencent.com",
        "Referer": "https://yuanbao.tencent.com/",
        "Cookie": cookie,
    }


def _feed_headers(token: str, eid: str) -> dict:
    # Referer 使用带 token/eid 的预览页地址
    referer = f"{FEED_PAGE_URL}?token={quote(str(token or ''), safe='')}&eid={quote(str(eid or ''), safe='')}"
    return {
        "User-Agent": CHROME_UA,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Content-Type": "application/json",
        "Origin": "https://channels.weixin.qq.com",
        "Referer": referer,
    }


def make_rid(now: float | None = None) -> str:
    """生成 _rid：unix 秒的十六进制 + '-' + 8 位随机十六进制。"""
    ts = int(now if now is not None else time.time())
    return f"{ts:x}-{secrets.token_hex(4)}"


def _json_or_none(r: httpx.Response) -> dict | None:
    try:
        d = r.json()
    except Exception:
        return None
    return d if isinstance(d, dict) else None


def _raise_for_auth(status: int, payload: dict | None, where: str) -> None:
    """把 401/403 或响应体中的未登录语义统一映射为 auth_required（使用规格要求的明确文案）。"""
    text = ""
    if isinstance(payload, dict):
        text = " ".join(str(payload.get(k) or "") for k in ("msg", "message", "errmsg", "error", "code"))
    if status in (401, 403) or re.search(r"401|403|未登录|登录失效|login|auth|token.*(无效|过期|失效)|cookie", text, re.I):
        raise SphAdapterError("auth_required", AUTH_MSG)


def _parse_result_url(share_url: str, cookie: str) -> tuple[str, str, str]:
    """第 1 步：调用元宝 get_parse_result，返回 (eid, token, wx_export_id)。

    - eid（playable_url 查询参数 eid）用作第 2 步 get_feed_info 的 exportId（上游实测唯一正确取值）；
    - token（playable_url 查询参数 token）用作 baseReq.generalToken，同时进入 Referer；
    - wx_export_id 仅做接口完整性校验与记录，不参与 feed 请求。
    """
    if not cookie:
        raise SphAdapterError("auth_required", AUTH_MSG)
    body = {"type": "video_channel_url", "url": share_url, "scene": 1}
    try:
        with _new_client(httpx.Timeout(20.0, read=30.0)) as client:
            r = client.post(YUANBAO_PARSE_API, json=body, headers=_yuanbao_headers(cookie), timeout=30.0)
    except httpx.TimeoutException:
        raise SphAdapterError("network", "请求元宝解析接口超时，请检查网络后重试")
    except httpx.HTTPError as e:
        raise SphAdapterError("network", f"请求元宝解析接口失败：{type(e).__name__} {str(e)[:120]}")
    payload = _json_or_none(r)
    _raise_for_auth(r.status_code, payload, "yuanbao")
    if not _ok_status(r.status_code):
        raise SphAdapterError("api_changed", f"元宝解析接口返回异常状态 HTTP {r.status_code}")
    if payload is None:
        raise SphAdapterError("api_changed", "元宝解析接口返回内容不是合法 JSON（接口可能已调整）")
    # 兼容 {"code":0,"data":{...}} 或 {"data":{...}}；code 非 0 且有错误信息时按语义报错
    code = payload.get("code")
    if code not in (None, 0, "0", 200, "200") and not isinstance(payload.get("data"), dict):
        msg = str(payload.get("msg") or payload.get("message") or "").strip()
        if re.search(r"登录|auth|login|cookie|token|凭证", msg, re.I):
            raise SphAdapterError("auth_required", AUTH_MSG)
        raise SphAdapterError("api_changed", f"元宝解析接口返回错误：{msg or ('code=' + str(code))}")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise SphAdapterError("api_changed", "元宝解析接口响应缺少 data 对象（接口可能已调整）")
    export_id = data.get("wx_export_id")
    playable = data.get("playable_url")
    if export_id is None or str(export_id).strip() == "" or not isinstance(playable, str) or not playable.strip():
        # 常见：分享链接失效 / 私密 / 非公开视频 / Cookie 权限不足
        msg = str(payload.get("msg") or data.get("msg") or "").strip()
        if re.search(r"登录|auth|login|cookie|token|凭证|权限", msg, re.I):
            raise SphAdapterError("auth_required", AUTH_MSG)
        raise SphAdapterError("invalid", f"该视频号分享链接无法解析（可能已失效、私密或非公开视频）{('：' + msg) if msg else ''}")
    qs = parse_qs(urlparse(playable).query)
    token = (qs.get("token") or [""])[0]
    eid = (qs.get("eid") or [""])[0]
    if not token:
        raise SphAdapterError("api_changed", "元宝返回的 playable_url 缺少 token 参数（接口可能已调整）")
    if not str(eid).strip():
        raise SphAdapterError("api_changed", "元宝返回的 playable_url 缺少 eid 参数（接口可能已调整）")
    return str(eid).strip(), str(token).strip(), str(export_id).strip()


def _fetch_feed_info(export_id: str, token: str) -> dict:
    """第 2 步：调用视频号 feed 预览接口，返回包含 feedInfo 的整个 data 对象。

    返回 data（而非仅 data.feedInfo），因为实测响应为
    {"data": {"authorInfo": {...}, "feedInfo": {...}, "errMsg": ..., "sceneInfo": ...}, "errCode": 0}：
    作者昵称/头像在 data.authorInfo，feedInfo 在元宝授权模式下含 objectDesc.media（视频直链），
    匿名/非授权模式仅含 description/coverUrl/picInfo 等公开元数据。
    视频号接口正常响应为 HTTP 201 Created（亦兼容 200）。
    export_id 必须是 playable_url 的 eid（不是 wx_export_id），Referer 使用同一 token/eid。
    """
    rid = make_rid()
    url = f"{FEED_INFO_API}?_rid={rid}&_pageUrl={FEED_PAGE_URL_ENCODED}"
    body = {"baseReq": {"generalToken": token}, "exportId": export_id}
    try:
        with _new_client(httpx.Timeout(20.0, read=30.0)) as client:
            r = client.post(url, json=body, headers=_feed_headers(token, export_id), timeout=30.0)
    except httpx.TimeoutException:
        raise SphAdapterError("network", "请求视频号预览接口超时，请稍后重试")
    except httpx.HTTPError as e:
        raise SphAdapterError("network", f"请求视频号预览接口失败：{type(e).__name__} {str(e)[:120]}")
    payload = _json_or_none(r)
    _raise_for_auth(r.status_code, payload, "channels")
    if not _ok_status(r.status_code):
        raise SphAdapterError("api_changed", f"视频号预览接口返回异常状态 HTTP {r.status_code}")
    if payload is None:
        raise SphAdapterError("api_changed", "视频号预览接口返回内容不是合法 JSON（接口可能已调整）")
    # 结构校验：{"errCode":0, "data":{"feedInfo":{...}, ...}}
    err_code = payload.get("errCode", payload.get("code"))
    if err_code not in (None, 0, "0", 200, "200"):
        msg = str(payload.get("errMsg") or payload.get("msg") or payload.get("message") or "").strip()
        if re.search(r"登录|auth|login|token|凭证|expired|过期|失效", msg, re.I):
            raise SphAdapterError("auth_required", AUTH_MSG)
        raise SphAdapterError("api_changed", f"视频号预览接口返回错误：{msg or ('code=' + str(err_code))}")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise SphAdapterError("api_changed", "视频号预览接口响应缺少 data 对象（接口可能已调整）")
    fi = data.get("feedInfo")
    if not isinstance(fi, dict) or not fi:
        msg = str(payload.get("errMsg") or payload.get("msg") or "").strip()
        err_msg = data.get("errMsg")
        if isinstance(err_msg, dict):
            msg = msg or str(err_msg.get("title") or err_msg.get("content") or "").strip()
        if re.search(r"登录|auth|login|token|凭证|expired|过期|失效", msg, re.I):
            raise SphAdapterError("auth_required", AUTH_MSG)
        if msg:
            # 实测：exportId 用错（如传 wx_export_id）/ 内容受限时返回 HTTP 201 + 空 feed +
            # data.errMsg={"type":2,"title":"此内容暂时无法播放"}；按「内容不可播放」返回 invalid，
            # 避免与「接口结构变化(api_changed)」混淆，也避免匿名兜底把原因误写成接口异常。
            raise SphAdapterError("invalid", f"该视频号内容暂不可播放（{msg}），可能为内容受限、已删除，或元宝 Cookie 登录账号无权查看该视频")
        raise SphAdapterError("api_changed", "视频号预览接口未返回 feedInfo（接口可能已调整或视频不可见）")
    return data


# ---------- feedInfo 元数据与清晰度提取 ----------
def _first_str(*vals) -> str:
    for v in vals:
        if isinstance(v, str) and v.strip():
            return v.strip()
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return str(v)
    return ""


def _get_dict(d, *keys) -> dict:
    cur = d
    for k in keys:
        if not isinstance(cur, dict):
            return {}
        cur = cur.get(k)
    return cur if isinstance(cur, dict) else {}


def _extract_media(feed_info: dict) -> dict:
    """定位视频媒体对象：objectDesc.media[0] / media[0] / objectDesc 自身。"""
    for container in (feed_info.get("objectDesc"), feed_info):
        if isinstance(container, dict):
            media = container.get("media")
            if isinstance(media, list):
                for m in media:
                    if isinstance(m, dict):
                        return m
            if isinstance(media, dict):
                return media
    od = feed_info.get("objectDesc")
    return od if isinstance(od, dict) else {}


def _extract_author(feed_info: dict, data: dict | None = None) -> tuple[str, str]:
    """作者昵称/uid：兼容 feedInfo.contact、feedInfo.author，以及 data.authorInfo（实测匿名/授权响应）。"""
    data = data if isinstance(data, dict) else {}
    contact = _get_dict(feed_info, "contact")
    od = _get_dict(feed_info, "objectDesc")
    contact2 = _get_dict(od, "contact")
    author_info = _get_dict(data, "authorInfo")
    nick = _first_str(
        feed_info.get("nickname"),
        contact.get("nickname"),
        contact2.get("nickname"),
        _get_dict(feed_info, "author").get("nickname"),
        author_info.get("nickname"),
        author_info.get("nickName"),
        od.get("nickname"),
        feed_info.get("authorName"),
    )
    uid = _first_str(
        contact.get("username"),
        contact.get("userName"),
        contact2.get("username"),
        _get_dict(feed_info, "author").get("id"),
        author_info.get("username"),
        author_info.get("userName"),
        feed_info.get("contactId"),
        feed_info.get("exportId"),
    )
    return nick or "-", uid


def _extract_cover(feed_info: dict, media: dict, data: dict | None = None) -> str:
    data = data if isinstance(data, dict) else {}
    od = _get_dict(feed_info, "objectDesc")
    author_info = _get_dict(data, "authorInfo")
    candidates = [
        media.get("coverUrl"),
        media.get("thumbUrl"),
        media.get("cover"),
        _get_dict(media, "cover").get("url"),
        _get_dict(media, "thumb").get("url"),
        od.get("coverUrl"),
        feed_info.get("coverUrl"),
        feed_info.get("cover"),
        data.get("coverUrl"),
        author_info.get("headImgUrl"),
    ]
    return _first_str(*candidates)


def _extract_pic_list(feed_info: dict, data: dict | None = None) -> list[str]:
    """图集（mediaType==2）图片列表：feedInfo.picInfo[].url。"""
    data = data if isinstance(data, dict) else {}
    pics: list[str] = []
    for container in (feed_info, data, _get_dict(feed_info, "objectDesc")):
        lst = container.get("picInfo") if isinstance(container, dict) else None
        if not isinstance(lst, list) or not lst:
            continue
        for item in lst:
            url = _first_str(item.get("url") if isinstance(item, dict) else item)
            if url and url not in pics:
                pics.append(url)
        if pics:
            break
    return pics


def _extract_title_desc(feed_info: dict, media: dict) -> tuple[str, str]:
    od = _get_dict(feed_info, "objectDesc")
    desc = _first_str(
        od.get("description"),
        media.get("description"),
        feed_info.get("description"),
        feed_info.get("desc"),
    )
    title = _first_str(
        feed_info.get("title"),
        od.get("title"),
        media.get("title"),
        desc.splitlines()[0][:80] if desc else "",
        "微信视频号视频",
    )
    if not desc:
        desc = title
    return title, desc


def _extract_duration(feed_info: dict, media: dict) -> int:
    od = _get_dict(feed_info, "objectDesc")
    raw = None
    for v in (
        media.get("duration"),
        media.get("videoPlayLen"),
        media.get("playLen"),
        feed_info.get("duration"),
        feed_info.get("videoPlayLen"),
        od.get("duration"),
    ):
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            raw = float(v)
            break
        if isinstance(v, str) and v.strip().isdigit():
            raw = float(v.strip())
            break
    if raw is None:
        return 0
    # 明显为毫秒的值换算为秒
    if raw > 100000:
        raw = raw / 1000.0
    return int(round(raw))


def _fmt_duration(sec) -> str:
    try:
        sec = int(round(float(sec or 0)))
    except Exception:
        return "-"
    if sec <= 0:
        return "-"
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _extract_qualities(feed_info: dict, media: dict) -> list[dict]:
    """视频直链抽取：h264VideoInfo.videoUrl → videoUrl → h265VideoInfo.videoUrl（去重，默认优先 h264）。

    兼容直链位于 media（objectDesc.media[0]）、feedInfo 顶层或 objectDesc 顶层。
    """
    def _src(qid: str) -> str:
        od = _get_dict(feed_info, "objectDesc")
        vals: list = []
        for o in (media, feed_info, od):
            if not isinstance(o, dict):
                continue
            if qid == "h264":
                vals.append(_get_dict(o, "h264VideoInfo").get("videoUrl"))
                vals.append(o.get("h264VideoUrl"))
                vals.append(_get_dict(o, "h264VideoInfo").get("url"))
            elif qid == "h265":
                vals.append(_get_dict(o, "h265VideoInfo").get("videoUrl"))
                vals.append(o.get("h265VideoUrl"))
            else:
                vals.append(o.get("videoUrl"))
                vals.append(o.get("playVideoUrl"))
        return _first_str(*vals)

    srcs = [("h264", _src("h264")), ("default", _src("default")), ("h265", _src("h265"))]
    seen: set[str] = set()
    out: list[dict] = []
    size_hint = 0
    for o in (media, feed_info):
        if not isinstance(o, dict):
            continue
        for k in ("fileSize", "videoSize", "size"):
            v = o.get(k)
            if isinstance(v, (int, float)) and v > 0:
                size_hint = int(v)
                break
            if isinstance(v, str) and v.strip().isdigit():
                size_hint = int(v.strip())
                break
        if size_hint:
            break
    for qid, url in srcs:
        if not url:
            continue
        url = url.strip()
        if url in seen:
            continue
        seen.add(url)
        _check_direct_url(url)
        out.append(
            {
                "id": qid,
                "label": QUALITY_LABEL.get(qid, qid),
                "codec": "h264" if qid == "h264" else ("h265" if qid == "h265" else "default"),
                "url": url,
                "size": size_hint if len(out) == 0 else 0,
                "best": len(out) == 0,
            }
        )
    # 保证顺序为 h264 → default → h265（默认优先 h264）
    order = {k: i for i, k in enumerate(QUALITY_ORDER)}
    out.sort(key=lambda x: order.get(x["id"], 9))
    if out:
        for i, q in enumerate(out):
            q["best"] = i == 0
    return out


def _desc_meta(fi: dict, data: dict | None = None) -> dict:
    """从 data（含 authorInfo/feedInfo）提取标题/描述/作者/封面/时长/宽高/图集。"""
    data = data if isinstance(data, dict) else {}
    media = _extract_media(fi)
    title, desc = _extract_title_desc(fi, media)
    uploader, uid = _extract_author(fi, data)
    pics = _extract_pic_list(fi, data)
    # 图集链接同样校验合法性（仅记录数量，不直接下发图片直链）
    for u in pics:
        _check_direct_url(u)
    return {
        "title": title,
        "description": desc,
        "uploader": uploader,
        "author_uid": uid,
        "cover": _extract_cover(fi, media, data),
        "duration": _extract_duration(fi, media),
        "width": media.get("videoWidth") or media.get("width") or 0,
        "height": media.get("videoHeight") or media.get("height") or 0,
        "media": media,
        "qualities": _extract_qualities(fi, media),
        "pic_list": pics,
        "is_album": bool(pics) and not _extract_qualities(fi, media),
    }


def _public_meta(meta: dict) -> dict:
    """预览返回给调用方/前端的元数据：不包含易过期的视频直链。"""
    return {
        "source_type": "sph",
        "title": meta.get("title") or "微信视频号视频",
        "description": meta.get("description") or "",
        "uploader": meta.get("uploader") or "-",
        "author_uid": meta.get("author_uid") or "",
        "cover": meta.get("cover") or "",
        "duration": int(meta.get("duration") or 0),
        "duration_str": _fmt_duration(meta.get("duration")),
        "width": meta.get("width") or 0,
        "height": meta.get("height") or 0,
        "qualities": [
            {
                "id": q["id"],
                "label": q["label"],
                "codec": q["codec"],
                "size": q.get("size") or 0,
                "best": bool(q.get("best")),
                "note": "下载开始时会重新解析获取最新直链",
            }
            for q in (meta.get("qualities") or [])
        ],
        "share_url": meta.get("share_url") or "",
        "expires_note": "视频直链有时效，任务开始下载时会重新解析获取最新直链",
    }


def _probe_detail(url: str, cookie: str | None) -> dict:
    """完整解析：返回 含直链的元数据 + 含作者信息的 data。"""
    share_url = normalize_share_link(url)
    if not cookie:
        raise SphAdapterError("auth_required", AUTH_MSG)
    eid, token, _wx_export_id = _parse_result_url(share_url, cookie)
    data = _fetch_feed_info(eid, token)
    fi = data.get("feedInfo") if isinstance(data.get("feedInfo"), dict) else {}
    m = _desc_meta(fi, data)
    out = {
        "title": m["title"],
        "description": m["description"],
        "uploader": m["uploader"],
        "author_uid": m["author_uid"],
        "cover": m["cover"],
        "duration": m["duration"],
        "width": m["width"],
        "height": m["height"],
        "qualities": m["qualities"],
        "is_album": m["is_album"],
        "album_count": len(m["pic_list"]),
        "share_url": share_url,
        "export_id": eid,
    }
    return out


def _short_uri(share_url: str) -> str:
    """从规范化链接 https://weixin.qq.com/sph/<id> 取 shortUri（<id>）。"""
    p = urlparse(share_url)
    sid = (p.path or "")[len(SPH_PATH_PREFIX):].strip("/")
    return sid


def _anon_feed_meta(share_url: str) -> dict | None:
    """匿名（无元宝凭证）获取视频号公开基础信息，仅用于展示，不返回/不下载视频直链。

    实测匿名模式 POST get_feed_info：JSON {"baseReq":{"generalToken":""},"shortUri":"<id>"}，
    正常返回 HTTP 201 + {"data":{"authorInfo":{...},"feedInfo":{"description","coverUrl","picInfo",...}},"errCode":0}；
    匿名模式不返回 objectDesc.media（视频直链需元宝授权），图集 picInfo 也可能为空。
    任何异常返回 None（调用方保留原错误，不伪造成功）。
    """
    sid = _short_uri(share_url)
    if not sid:
        return None
    rid = make_rid()
    url = f"{FEED_INFO_API}?_rid={rid}&_pageUrl={FEED_PAGE_URL_ENCODED}"
    body = {"baseReq": {"generalToken": ""}, "shortUri": sid}
    headers = {
        "User-Agent": CHROME_UA,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Content-Type": "application/json",
        "Origin": "https://channels.weixin.qq.com",
        "Referer": FEED_PAGE_URL,
    }
    try:
        with _new_client(httpx.Timeout(20.0, read=30.0)) as client:
            r = client.post(url, json=body, headers=headers, timeout=30.0)
    except Exception:
        return None
    if not _ok_status(r.status_code):
        return None
    payload = _json_or_none(r)
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    fi = data.get("feedInfo")
    if not isinstance(fi, dict) or not fi:
        return None
    m = _desc_meta(fi, data)
    return {
        "title": m["title"],
        "description": m["description"],
        "uploader": m["uploader"],
        "author_uid": m["author_uid"],
        "cover": m["cover"],
        "duration": m["duration"],
        "width": m["width"],
        "height": m["height"],
        "qualities": [],
        "is_album": bool(m["pic_list"]) or (not m["qualities"]),
        "album_count": len(m["pic_list"]),
        "share_url": share_url,
        "export_id": "",
    }


def _public_anon_meta(meta: dict, reason: str) -> dict:
    """匿名兜底结果：仅公开基础信息 + 需在设置中配置/更新元宝 Cookie 的提示，不伪造可下载性。"""
    out = _public_meta(meta)
    out["qualities"] = []
    out["has_playable"] = False
    out["auth_hint"] = reason or AUTH_MSG
    out["expires_note"] = "当前仅获取到公开基础信息，未取得可下载的视频直链；请确认已保存有效的腾讯元宝 Cookie 后重试"
    return out


def probe(url: str, cookie: str | None = None) -> dict:
    """解析视频号分享链接（预览）：返回标题/描述/作者/封面/时长/清晰度档位，不返回直链。

    正常路径：元宝解析 + 视频号 feed 预览（携带元宝 Cookie）→ 视频直链档位（不下发直链）。
    兜底：若元宝/feed 响应异常（非网络问题）导致未取得视频流，则尝试匿名 feed 接口仅获取公开基础信息
    （标题/描述/作者/封面），返回 qualities=[] 与 auth_hint（需配置/更新元宝 Cookie），绝不伪造可下载性。
    """
    share_url = normalize_share_link(url)
    if not cookie:
        raise SphAdapterError("auth_required", AUTH_MSG)
    hint = "元宝 Cookie 可能已失效或该作品为图集/非公开视频，当前仅解析到公开基础信息；请更新元宝 Cookie 后重试"
    try:
        meta = _probe_detail(share_url, cookie)
    except SphAdapterError as e:
        # 仅对「接口异常/响应结构不符」做匿名基础信息兜底；网络错误、凭证错误、直链非法直接抛出
        if e.code == "api_changed" and not e.message.startswith("视频直链"):
            anon = _anon_feed_meta(share_url)
            if anon and (anon.get("title") or anon.get("description") or anon.get("uploader") != "-"):
                return _public_anon_meta(anon, f"元宝/视频号接口返回异常（{e.message}），当前仅解析公开基础信息，尚未取得可下载视频流；请更新元宝 Cookie 后重试")
        raise
    qualities = meta["qualities"]
    if not qualities:
        if meta.get("is_album"):
            raise SphAdapterError("unsupported", f"该视频号内容为图集（{meta.get('album_count') or 0} 张图片），当前仅支持视频号视频下载")
        # 授权响应未返回视频流：尝试匿名接口取公开基础信息（不伪造可下载性，qualities 保持为空）
        anon = _anon_feed_meta(share_url)
        if anon and (anon.get("title") or anon.get("description")):
            return _public_anon_meta(anon, hint)
        raise SphAdapterError("invalid", "该视频号内容未返回可下载的视频流（可能为图片/直播/私密内容或已失效）")
    return _public_meta(meta)


def _probe_full(url: str, cookie: str | None) -> dict:
    """内部使用：返回包含最新视频直链的完整元数据（下载阶段调用）。"""
    meta = _probe_detail(url, cookie)
    if not meta["qualities"]:
        if meta.get("is_album"):
            raise SphAdapterError("unsupported", f"该视频号内容为图集（{meta.get('album_count') or 0} 张图片），当前仅支持视频号视频下载")
        raise SphAdapterError("invalid", "该视频号内容未返回可下载的视频流（可能为图片/直播/私密内容或已失效）")
    return meta


# ---------- 下载 ----------
def _download_headers() -> dict:
    """直链下载请求头：Chrome UA + Referer https://channels.weixin.qq.com/（不携带元宝 Cookie）。"""
    return {
        "User-Agent": CHROME_UA,
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Referer": DOWNLOAD_REFERER,
    }


def _unique_path(dl_dir: Path, name: str) -> Path:
    n = sanitize_filename(name, max_len=150) or "sph_video"
    if not n.lower().endswith(".mp4"):
        n = f"{n}.mp4"
    cand = dl_dir / n
    if not cand.exists():
        return cand
    stem = Path(n).stem
    i = 1
    while True:
        c2 = dl_dir / f"{stem} ({i}).mp4"
        if not c2.exists():
            return c2
        i += 1


def _stream_to_file(
    client: httpx.Client,
    url: str,
    dest: Path,
    headers: dict,
    stop_cb=None,
    speed_limit_bps: int = 0,
    progress_cb=None,
    total_size_hint: int = 0,
) -> int:
    """流式下载到 dest.part 后原子替换；支持停止回调、限速、进度回调；任何失败都清理 .part。"""
    part = Path(str(dest) + ".part")
    got = 0
    try:
        with client.stream("GET", url, headers=headers, follow_redirects=True, timeout=httpx.Timeout(20.0, read=60.0)) as r:
            if r.status_code in (401, 403):
                raise SphAdapterError("auth_required", AUTH_MSG)
            if r.status_code not in (200, 206):
                if r.status_code == 404:
                    raise SphAdapterError("expired", "视频直链不存在或已过期（HTTP 404）")
                raise SphAdapterError("network", f"视频下载返回 HTTP {r.status_code}")
            clen = r.headers.get("content-length")
            total = int(clen) if clen and str(clen).isdigit() else int(total_size_hint or 0)
            started = time.monotonic()
            last_emit = 0.0
            with open(part, "wb") as fp:
                for chunk in r.iter_bytes(64 * 1024):
                    if stop_cb and stop_cb():
                        raise SphAdapterError("cancelled", "cancelled")
                    if not chunk:
                        continue
                    fp.write(chunk)
                    got += len(chunk)
                    if speed_limit_bps and speed_limit_bps > 0:
                        elapsed = time.monotonic() - started
                        expect = got / speed_limit_bps
                        if expect > elapsed:
                            time.sleep(min(expect - elapsed, 0.5))
                    now = time.monotonic()
                    if progress_cb and now - last_emit >= 0.3:
                        last_emit = now
                        el = max(now - started, 0.001)
                        progress_cb(got, total, got / el)
        if stop_cb and stop_cb():
            raise SphAdapterError("cancelled", "cancelled")
        part.replace(dest)
        return got
    except SphAdapterError:
        _safe_unlink(part)
        raise
    except (httpx.TimeoutException, httpx.TransportError) as e:
        _safe_unlink(part)
        raise SphAdapterError("network", f"视频下载中断：{type(e).__name__} {str(e)[:150]}")
    except OSError as e:
        _safe_unlink(part)
        raise SphAdapterError("network", f"写入本地文件失败：{str(e)[:150]}")


def _safe_unlink(p: Path) -> None:
    try:
        if p.exists():
            p.unlink()
    except Exception:
        pass


def download_share(
    url: str,
    options: dict | None = None,
    dl_dir: Path | None = None,
    cookie: str | None = None,
    progress_cb=None,
    stop_cb=None,
    speed_limit_kbps: int = 0,
    track_cb=None,
    meta_cb=None,
) -> list[Path]:
    """下载视频号视频到 dl_dir：下载开始时重新解析获取最新直链，流式写入 .part 后 os.replace 原子落盘。

    - 直链有时效：绝不使用解析卡片阶段的旧直链；
    - 进度 / 取消 / 限速 / 失败清理 .part 均支持；
    - Cookie 缺失/过期或第三方 401/403 统一返回明文提示 AUTH_MSG。
    """
    options = dict(options or {})
    if dl_dir is None:
        raise SphAdapterError("invalid", "缺少下载目录")
    dl_dir = Path(dl_dir)
    dl_dir.mkdir(parents=True, exist_ok=True)
    if not cookie:
        raise SphAdapterError("auth_required", AUTH_MSG)
    # 下载开始：重新解析获取最新直链（不复用首次预览结果）
    meta = _probe_full(url, cookie)
    if meta_cb:
        meta_cb(meta)
    qualities = meta.get("qualities") or []
    if not qualities:
        raise SphAdapterError("invalid", "未获取到可下载的视频直链")
    wanted = str(options.get("quality_id") or "").strip()
    q = next((x for x in qualities if str(x.get("id")) == wanted), None) if wanted else None
    if q is None:
        q = next((x for x in qualities if x.get("best")), qualities[0])
    video_url = q.get("url") or ""
    if not video_url:
        raise SphAdapterError("api_changed", "未获取到可下载的视频直链")
    title = sanitize_filename(meta.get("title") or "微信视频号视频", max_len=110) or "微信视频号视频"
    qid = str(q.get("id") or "")
    suffix = "" if qid in ("", "default") else f"_{qid}"
    dest = _unique_path(dl_dir, f"{title}{suffix}")
    if track_cb:
        track_cb(dest)
    limit_bps = int(speed_limit_kbps or 0) * 1024
    total_hint = int(q.get("size") or 0)
    last = {"t": 0.0}

    def _pv(got, total, speed):
        now = time.time()
        if got < (total or 0) and now - last["t"] < 0.35:
            return
        last["t"] = now
        if progress_cb:
            progress_cb(float(got), float(total or total_hint), float(speed), dest.name)

    if progress_cb:
        progress_cb(0.0, float(total_hint), 0.0, dest.name)
    with _new_client(httpx.Timeout(20.0, read=60.0)) as client:
        _stream_to_file(
            client,
            video_url,
            dest,
            _download_headers(),
            stop_cb=stop_cb,
            speed_limit_bps=limit_bps,
            progress_cb=_pv,
            total_size_hint=total_hint,
        )
    produced = [dest]
    if progress_cb:
        sz = dest.stat().st_size if dest.exists() else 0
        progress_cb(float(sz), float(sz), 0.0, dest.name)
    return produced
