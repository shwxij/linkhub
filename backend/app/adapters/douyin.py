# 抖音适配器：分享页 SSR 元数据解析（_ROUTER_DATA）+ 无水印流探测 + 真实下载（视频 / 图文图集）
#
# 背景与结论（实测 2026-12）：
# - yt-dlp 的 DouyinIE 仅支持 www.douyin.com/video/<id>，且走 aweme/detail Web 接口，
#   无登录 Cookie 时返回 403（Blocked by ArgusSecurityPlugin / Fresh cookies needed），当前不可单独依赖。
# - 移动端分享页 https://www.iesdouyin.com/share/{video|note}/<aweme_id>/ 的 HTML 内嵌
#   window._ROUTER_DATA，含 item_list（标题/作者/时长/视频流 uri/图集 images），无需登录即可解析；
#   短链 https://v.douyin.com/xxx/ 302 跳转到该分享页。
# - 视频播放地址 https://aweme.snssdk.com/aweme/v1/play/?video_id=<uri>&ratio=<档位>
#   会 302 到 douyinvod CDN，按 ratio 返回不同码率/分辨率的无水印 MP4（playwm 为带水印版本，不使用）。
#   档位存在性通过 Range: bytes=0-0 读取 Content-Range 总长度探测（去重后按顺序 540p/720p/1080p/1440p）。
# - 图集（图文笔记）：images[].url_list 中的 .jpeg 为无水印原图（download_url_list 为带水印版本，不使用）。
# - 如实报告：分享页触发风控（返回不含 _ROUTER_DATA 的挑战页）、链接已失效/私密、区域限制等均明确报错。
from __future__ import annotations

import re
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

from ..config import ALLOWED_DOUYIN_DOMAINS
from ..security import check_url_allowed, sanitize_filename

MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
REFERER = "https://www.douyin.com/"
PLAY_API = "https://aweme.snssdk.com/aweme/v1/play/"

# 无水印清晰度档位（顺序即探测优先级；实测 1440p 与 1080p 返回同一文件，去重后不展示）
RATIO_LABELS = [("540p", "标清 540P"), ("720p", "高清 720P"), ("1080p", "超清 1080P"), ("1440p", "2K 1440P")]


class DouyinAdapterError(Exception):
    """状态化错误：code in {invalid, unsupported, blocked, expired, region, network, cancelled, api_changed}"""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


def _headers(cookie: str | None = None) -> dict:
    h = {
        "User-Agent": MOBILE_UA,
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Referer": REFERER,
    }
    if cookie:
        h["Cookie"] = cookie
    return h


def check_url(url: str) -> None:
    ok, reason = check_url_allowed(url, ALLOWED_DOUYIN_DOMAINS)
    if not ok:
        raise DouyinAdapterError("unsupported", reason)


def _extract_aweme_id(url: str) -> str | None:
    m = re.search(r"/(?:video|note)/(\d{8,25})", url or "")
    if m:
        return m.group(1)
    try:
        from urllib.parse import parse_qs

        qs = parse_qs(urlparse(url).query)
        for k in ("modal_id", "aweme_id"):
            v = (qs.get(k) or [""])[0]
            if v.isdigit() and len(v) >= 8:
                return v
    except Exception:
        pass
    return None


def _extract_router_data(html: str) -> dict | None:
    """从分享页 HTML 中提取 window._ROUTER_DATA JSON（稳健：按 script 标签定位后括号配平解析）。"""
    import json

    m = re.search(r"window\._ROUTER_DATA\s*=\s*", html or "")
    if not m:
        return None
    start = m.end()
    # 找 JSON 对象结尾：借 json.JSONDecoder.raw_decode 自动配平（避免 regex 非贪婪被字符串内 </script> 干扰）
    try:
        obj, _end = json.JSONDecoder().raw_decode(html[start:].lstrip())
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _find_item(router_data: dict) -> dict | None:
    """在 _ROUTER_DATA.loaderData 的页面节点中定位 videoInfoRes.item_list[0]。"""
    ld = (router_data or {}).get("loaderData") or {}
    for _k, v in ld.items():
        if isinstance(v, dict):
            vi = v.get("videoInfoRes")
            if isinstance(vi, dict):
                items = vi.get("item_list") or []
                if items and isinstance(items[0], dict):
                    return items[0]
                return None
    return None


def _is_challenge_page(html: str) -> bool:
    """风控挑战页：长度很小且不含 _ROUTER_DATA（实测 2.5KB）。"""
    t = html or ""
    return ("window._ROUTER_DATA" not in t) and (len(t) < 20000) and ("argus" in t.lower() or "<script" in t)


def _play_url(uri: str, ratio: str | None = None) -> str:
    u = f"{PLAY_API}?line=0&logo_name=aweme_diversion_search&video_id={uri}"
    if ratio:
        u += f"&ratio={ratio}"
    return u


def _pick_cover(item: dict) -> str | None:
    v = item.get("video") or {}
    for key in ("cover", "origin_cover", "dynamic_cover"):
        c = v.get(key) or {}
        urls = c.get("url_list") or []
        if urls:
            return urls[0]
    return None


def _pick_images(item: dict) -> list[str]:
    """图集无水印原图：images[].url_list 中优先 .jpeg（download_url_list 为带水印版本，不使用）。"""
    out: list[str] = []
    for im in item.get("images") or []:
        if not isinstance(im, dict):
            continue
        urls = [u for u in (im.get("url_list") or []) if isinstance(u, str) and u]
        if not urls:
            continue
        jpeg = [u for u in urls if ".jpeg" in u.lower() or ".jpg" in u.lower()]
        out.append((jpeg or urls)[0])
    return out


def _fmt_duration(sec) -> str:
    if not sec:
        return "-"
    try:
        sec = int(round(float(sec)))
    except Exception:
        return "-"
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _author_name(item: dict) -> str:
    a = item.get("author") or {}
    return a.get("nickname") or a.get("unique_id") or a.get("short_id") or ""


def _probe_one_ratio(uri: str, ratio: str, cookie: str | None = None) -> int:
    """探测单个档位：Range: bytes=0-0 请求，读取 Content-Range 总长度；失败返回 0。"""
    try:
        with httpx.Client(timeout=httpx.Timeout(15.0), follow_redirects=True) as client:
            r = client.get(
                _play_url(uri, ratio),
                headers={**_headers(cookie), "Range": "bytes=0-0"},
                timeout=15.0,
            )
            if r.status_code not in (200, 206):
                return 0
            cr = r.headers.get("content-range") or ""
            total = 0
            if "/" in cr:
                try:
                    total = int(cr.rsplit("/", 1)[-1])
                except Exception:
                    total = 0
            if total <= 0:
                cl = r.headers.get("content-length")
                total = int(cl) if cl and str(cl).isdigit() else 0
            return total if total > 0 else 0
    except Exception:
        return 0


def _probe_ratio_sizes(uri: str, cookie: str | None = None) -> dict[str, int]:
    """并行探测各清晰度档位（每档独立短连接），返回 {ratio: size}；失败档位不写入。"""
    from concurrent.futures import ThreadPoolExecutor

    ratios = [r for r, _label in RATIO_LABELS]
    sizes: dict[str, int] = {}
    with ThreadPoolExecutor(max_workers=min(4, len(ratios))) as pool:
        futs = {pool.submit(_probe_one_ratio, uri, r, cookie): r for r in ratios}
        for fut, r in futs.items():
            try:
                sz = fut.result(timeout=25.0)
            except Exception:
                sz = 0
            if sz:
                sizes[r] = sz
    return sizes


def _build_qualities(uri: str, sizes: dict[str, int]) -> list[dict]:
    """按自定义比例命名档位；去重（1440p 与 1080p 实测常为同一文件）并保持顺序。"""
    label_map = dict(RATIO_LABELS)
    qualities: list[dict] = []
    seen_sizes: set[int] = set()
    best = max(sizes.values()) if sizes else 0
    for ratio, _label in RATIO_LABELS:
        sz = sizes.get(ratio)
        if not sz:
            continue
        if sz in seen_sizes:
            continue
        seen_sizes.add(sz)
        qualities.append(
            {
                "id": ratio,
                "ratio": ratio,
                "label": label_map.get(ratio, ratio),
                "size": sz,
                "best": sz == best,
                "url": _play_url(uri, ratio),
            }
        )
    # 若全部档位探测失败但确知有视频流，则退化为默认档（不指定 ratio，由服务端返回默认清晰度）
    if not qualities and uri:
        qualities.append({"id": "default", "ratio": None, "label": "默认清晰度", "size": 0, "best": True, "url": _play_url(uri)})
    return qualities


def probe(url: str, cookie: str | None = None) -> dict:
    """解析抖音分享链接（短链 / 分享页 / 网页链接）的元数据、清晰度档位；图集返回无水印图片列表。"""
    check_url(url)
    final_url = url

    def _is_ok(text: str) -> bool:
        return bool(text) and "window._ROUTER_DATA" in text

    with httpx.Client(timeout=httpx.Timeout(15.0), follow_redirects=True) as client:
        # 1) 短链解析：v.douyin.com/xxx → 302 → iesdouyin share 页（或直接抓取）
        html = ""
        if _extract_aweme_id(final_url) is None:
            try:
                r = client.get(final_url, headers=_headers(cookie), timeout=20.0)
            except httpx.TimeoutException:
                raise DouyinAdapterError("network", "解析抖音短链超时，请检查网络后重试")
            except httpx.HTTPError as e:
                raise DouyinAdapterError("network", f"解析抖音短链失败：{type(e).__name__} {str(e)[:120]}")
            final_url = str(r.url)
            html = r.text or ""
        aid = _extract_aweme_id(final_url) or _extract_aweme_id(url)
        if not aid:
            # 短链可能落在 www.douyin.com/video/<id>，已被 _extract_aweme_id 覆盖；否则报错
            raise DouyinAdapterError("invalid", "无法从链接中识别抖音作品 ID（请使用 App 分享链接或作品页地址）")

        kinds: list[str] = []
        first_kind = "note" if re.search(r"/(?:note)/\d+", final_url or "") else "video"
        kinds.append(first_kind)
        kinds.append("video" if first_kind == "note" else "note")

        def _fetch_share(kind_try: str) -> tuple[str, str]:
            share = f"https://www.iesdouyin.com/share/{kind_try}/{aid}/"
            try:
                rr = client.get(share, headers=_headers(cookie), timeout=20.0)
            except httpx.TimeoutException:
                raise DouyinAdapterError("network", "获取抖音分享页超时，请稍后重试")
            except httpx.HTTPError as e:
                raise DouyinAdapterError("network", f"获取抖音分享页失败：{type(e).__name__} {str(e)[:120]}")
            return (rr.text or ""), str(rr.url)

        # 2) 若尚未拿到分享页内容（或拿到的是网页版壳），改抓移动端分享页（SSR 内嵌 _ROUTER_DATA）
        if not _is_ok(html):
            html, final_url = _fetch_share(kinds[0])
            # 若猜错 video/note 类型（分享页会重定向到正确类型），按最终 URL 再试另一种
            if not _is_ok(html):
                h2, u2 = _fetch_share(kinds[1])
                if _is_ok(h2):
                    html, final_url = h2, u2

        # 3) 风控挑战页兜底：先访问首页暖身（client 会话自动保存 __ac_nonce / ttwid），再重试分享页一次
        if not _is_ok(html) and _is_challenge_page(html):
            try:
                client.get("https://www.douyin.com/", headers=_headers(cookie), timeout=15.0)
            except Exception:
                pass
            for kind_try in kinds:
                try:
                    h3, u3 = _fetch_share(kind_try)
                except DouyinAdapterError:
                    continue
                if _is_ok(h3):
                    html, final_url = h3, u3
                    break
                html = h3

    router_data = _extract_router_data(html)
    if router_data is None:
        if _is_challenge_page(html):
            raise DouyinAdapterError("blocked", "抖音分享页触发风控校验（返回验证页），请稍后重试或在设置中配置自己的抖音 Cookie")
        raise DouyinAdapterError("api_changed", "抖音分享页结构异常（未找到 _ROUTER_DATA），可能为链接已失效或页面调整")
    item = _find_item(router_data)
    if item is None:
        raise DouyinAdapterError("expired", "作品不存在、已删除、私密或需登录后查看（分享页未返回作品数据）")
    aweme_id = str(item.get("aweme_id") or aid)
    desc = (item.get("desc") or "").strip()
    title = desc or f"抖音作品 {aweme_id}"
    author = _author_name(item)
    v = item.get("video") or {}
    duration_ms = v.get("duration")
    duration = (float(duration_ms) / 1000.0) if duration_ms else None
    images = _pick_images(item)
    # 注意：抖音分享页把视频/图集统一放在 /share/note/<id>/ 路径下（实测视频也如此），
    # 因此类型仅以作品数据结构判定，不看 URL 路径。
    is_note = bool(images) or int(item.get("aweme_type") or 0) == 2 and not (item.get("video") or {}).get("play_addr")
    qualities: list[dict] = []
    if not is_note:
        pa = v.get("play_addr") or {}
        uri = pa.get("uri") if isinstance(pa.get("uri"), str) else ""
        if uri and "://" in uri:
            # 若已是完整地址，直接使用（无法按 ratio 探测）
            qualities = [{"id": "default", "ratio": None, "label": "默认清晰度", "size": 0, "best": True, "url": uri}]
        elif uri:
            sizes = _probe_ratio_sizes(uri, cookie)
            qualities = _build_qualities(uri, sizes)
    return {
        "aweme_id": aweme_id,
        "is_note": is_note,
        "title": title,
        "desc": desc,
        "cover": _pick_cover(item),
        "duration": duration,
        "duration_str": _fmt_duration(duration),
        "uploader": author,
        "author_uid": (item.get("author") or {}).get("unique_id") or (item.get("author") or {}).get("short_id") or "",
        "qualities": qualities,
        "images": images,
        "image_count": len(images),
        "width": v.get("width"),
        "height": v.get("height"),
        "music_title": (item.get("music") or {}).get("title") or "",
        "share_url": f"https://www.douyin.com/{'note' if is_note else 'video'}/{aweme_id}",
        "final_url": final_url,
        "raw_url": url,
    }


def _unique_name(name: str, used: set[str], max_len: int = 150) -> str:
    """在 used 集合中去重，返回最终文件名（不含路径）。"""
    n = sanitize_filename(name, max_len=max_len)
    if not n:
        n = "douyin"
    if n.lower() not in used:
        used.add(n.lower())
        return n
    stem = Path(n).stem
    suf = Path(n).suffix
    i = 1
    while True:
        cand = f"{stem} ({i}){suf}"
        if cand.lower() not in used:
            used.add(cand.lower())
            return cand
        i += 1


def probe_meta_for_task(url: str, cookie: str | None = None) -> dict:
    """任务执行阶段重新解析（获取最新的播放 uri 与图集地址；链接过期/风控时如实报错）。"""
    return probe(url, cookie=cookie)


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
    """流式下载到 dest.part 再原子替换；返回写入字节数。支持停止回调、限速、进度回调。"""
    part = Path(str(dest) + ".part")
    got = 0
    try:
        with client.stream("GET", url, headers=headers, follow_redirects=True, timeout=httpx.Timeout(20.0, read=60.0)) as r:
            if r.status_code not in (200, 206):
                if r.status_code in (403, 401):
                    raise DouyinAdapterError("expired", f"下载地址被拒绝（HTTP {r.status_code}）：链接可能已过期，请重试任务")
                if r.status_code == 404:
                    raise DouyinAdapterError("expired", "下载地址不存在或已过期（HTTP 404）")
                raise DouyinAdapterError("network", f"下载返回 HTTP {r.status_code}")
            clen = r.headers.get("content-length")
            total = int(clen) if clen and str(clen).isdigit() else int(total_size_hint or 0)
            started = time.monotonic()
            last_emit = 0.0
            with open(part, "wb") as fp:
                for chunk in r.iter_bytes(64 * 1024):
                    if stop_cb and stop_cb():
                        raise DouyinAdapterError("cancelled", "cancelled")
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
            raise DouyinAdapterError("cancelled", "cancelled")
        part.replace(dest)
        return got
    except DouyinAdapterError:
        try:
            if part.exists():
                part.unlink()
        except Exception:
            pass
        raise
    except (httpx.TimeoutException, httpx.TransportError) as e:
        try:
            if part.exists():
                part.unlink()
        except Exception:
            pass
        raise DouyinAdapterError("network", f"下载中断：{type(e).__name__} {str(e)[:150]}")
    except OSError as e:
        try:
            if part.exists():
                part.unlink()
        except Exception:
            pass
        raise DouyinAdapterError("network", f"写入本地文件失败：{str(e)[:150]}")


def download(
    url: str,
    options: dict | None,
    dl_dir: Path,
    cookie: str | None = None,
    progress_cb=None,
    stop_cb=None,
    speed_limit_kbps: int = 0,
    track_cb=None,
    meta_cb=None,
) -> list[Path]:
    """真实下载抖音作品到 dl_dir：视频（按所选清晰度档位 ratio）或图文图集（逐张无水印原图）。

    返回最终产物路径列表；失败抛 DouyinAdapterError（code = cancelled 时表示被暂停/取消中止）。
    """
    options = dict(options or {})
    dl_dir = Path(dl_dir)
    dl_dir.mkdir(parents=True, exist_ok=True)
    meta = probe_meta_for_task(url, cookie=cookie)
    if meta_cb:
        meta_cb(meta)
    title = sanitize_filename(meta.get("title") or f"抖音作品 {meta.get('aweme_id')}", max_len=120) or f"douyin_{meta.get('aweme_id')}"
    is_note = bool(meta.get("is_note"))
    limit_bps = int(speed_limit_kbps or 0) * 1024
    produced: list[Path] = []
    last_emit = {"t": 0.0, "done": 0.0}

    def _emit(done_total: float, total_total: float, cur_name: str | None = None, force: bool = False):
        now = time.time()
        if not force and now - last_emit["t"] < 0.4:
            return
        last_emit["t"] = now
        if progress_cb:
            progress_cb(float(done_total), float(total_total), 0.0, cur_name)

    with httpx.Client(timeout=httpx.Timeout(20.0), follow_redirects=True) as client:
        if is_note:
            imgs = list(meta.get("images") or [])
            if not imgs:
                raise DouyinAdapterError("expired", "图集作品未返回可下载图片（可能已删除或受限）")
            # 预估总大小：未知，用 0；下载进度按“已完成张数/总张数”计
            used: set[str] = set()
            n = len(imgs)
            for i, img_url in enumerate(imgs):
                if stop_cb and stop_cb():
                    raise DouyinAdapterError("cancelled", "cancelled")
                # 扩展名依据 URL 中下载的 .jpeg 后缀（无水印原图），否则按响应类型
                fname = _unique_name(f"{title}_{i + 1:02d}.jpg", used)
                dest = dl_dir / fname
                if track_cb:
                    track_cb(dest)
                _emit(i, n, fname, force=True)

                def _p(got, total, speed, _i=i, _fn=fname):
                    _emit(_i + (got / total if total else 0.5), n, _fn)

                _stream_to_file(client, img_url, dest, _headers(cookie), stop_cb=stop_cb, progress_cb=_p)
                produced.append(dest)
                _emit(i + 1, n, fname, force=True)
            return produced

        # 视频：按所选档位（ratio）下载
        qualities = meta.get("qualities") or []
        if not qualities:
            raise DouyinAdapterError("expired", "未获取到可下载的视频流（可能为受限作品）")
        wanted = str(options.get("quality_id") or "").strip()
        q = None
        if wanted:
            q = next((x for x in qualities if str(x.get("id")) == wanted), None)
        if q is None:
            q = next((x for x in qualities if x.get("best")), qualities[0])
        video_url = q.get("url") or ""
        if not video_url:
            raise DouyinAdapterError("expired", "未获取到可下载的视频地址")
        # 标题 + 清晰度后缀，避免同作品不同清晰度互相覆盖
        qlabel = q.get("id") or ""
        suffix = "" if qlabel in ("", "default") else f"_{qlabel}"
        fname = _unique_name(f"{title}{suffix}.mp4", set())
        dest = dl_dir / fname
        if track_cb:
            track_cb(dest)
        total_hint = int(q.get("size") or 0)

        def _pv(got, total, speed):
            _emit(got, total or total_hint, fname)

        _stream_to_file(
            client,
            video_url,
            dest,
            {**_headers(cookie)},
            stop_cb=stop_cb,
            speed_limit_bps=limit_bps,
            progress_cb=_pv,
            total_size_hint=total_hint,
        )
        produced.append(dest)
        _emit(dest.stat().st_size if dest.exists() else 0, dest.stat().st_size if dest.exists() else 0, fname, force=True)
        return produced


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
    """兼容性封装：与 quark.download_share 类似的签名。"""
    if dl_dir is None:
        raise DouyinAdapterError("invalid", "缺少下载目录")
    return download(
        url,
        options=options,
        dl_dir=Path(dl_dir),
        cookie=cookie,
        progress_cb=progress_cb,
        stop_cb=stop_cb,
        speed_limit_kbps=speed_limit_kbps,
        track_cb=track_cb,
        meta_cb=meta_cb,
    )
