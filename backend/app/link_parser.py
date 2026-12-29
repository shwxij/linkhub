# 链接提取与分类：B站 / 抖音 / 夸克 / 视频号 / 磁力
from __future__ import annotations

import re

MAGNET_RE = re.compile(r"magnet:\?xt=urn:btih:[0-9a-fA-F]{32,40}[^\s\"'<>]*", re.IGNORECASE)
URL_RE = re.compile(r"https?://[^\s\"'<>（）()\[\]{}，。、]+", re.IGNORECASE)

BILI_HOSTS = ("bilibili.com", "www.bilibili.com", "m.bilibili.com", "b23.tv")
# 抖音：网页版 www.douyin.com / m.douyin.com、短链 v.douyin.com、分享页 iesdouyin.com（含 i.douyin.com 等子域按后缀匹配）
DOUYIN_HOSTS = ("douyin.com", "www.douyin.com", "m.douyin.com", "v.douyin.com", "iesdouyin.com", "www.iesdouyin.com")
QUARK_HOSTS = ("pan.quark.cn",)
# 微信视频号：仅公开分享链接 https://weixin.qq.com/sph/<id>
SPH_HOSTS = ("weixin.qq.com",)
SPH_PATH_PREFIX = "/sph/"


def classify_link(url: str) -> tuple[bool, str, str]:
    """返回 (is_supported, source_type, normalized_url_or_reason)。"""
    from urllib.parse import urlparse, parse_qs

    u = urlparse(url)
    if u.scheme.lower() not in ("http", "https"):
        return False, "unknown", f"不支持的链接协议: {u.scheme}"
    host = (u.hostname or "").lower()
    if host in BILI_HOSTS or host.endswith(".bilibili.com"):
        return True, "bilibili", url
    if host in DOUYIN_HOSTS or host.endswith(".douyin.com") or host.endswith(".iesdouyin.com"):
        return True, "douyin", url
    if host in QUARK_HOSTS:
        # 规范化：去掉查询串中多余参数但保留 pwd
        return True, "quark", url
    if host in SPH_HOSTS:
        # 视频号：仅 https://weixin.qq.com/sph/<id>，规范化后返回（去查询串/片段/尾部标点）
        raw = (url or "").strip().rstrip(".,;:!?)]}>'\"，。；：！？、）】》」』”’")
        p = urlparse(raw)
        path = p.path or ""
        if p.scheme.lower() == "https" and path.startswith(SPH_PATH_PREFIX) and len(path) > len(SPH_PATH_PREFIX):
            sid = path[len(SPH_PATH_PREFIX):]
            if re.fullmatch(r"[A-Za-z0-9_\-%.~]+", sid):
                return True, "sph", f"https://{SPH_HOSTS[0]}{SPH_PATH_PREFIX}{sid}"
        # 非 /sph/ 路径或其他协议：明确不支持（不把任意 weixin.qq.com 链接当分享链接）
        return False, "unknown", "仅支持微信视频号公开分享链接（https://weixin.qq.com/sph/...）"
    return False, "unknown", f"不支持的链接域名: {host}"


def extract_links(text: str) -> dict:
    """从粘贴文本中提取所有链接并分类。"""
    found: list[dict] = []
    seen = set()
    # 先提取磁力
    for m in MAGNET_RE.findall(text):
        if m not in seen:
            seen.add(m)
            found.append({"raw": m, "type": "bt", "url": m, "supported": True})
    # 再提取 http(s) URL（排除已在磁力里的）
    for m in URL_RE.findall(text):
        raw = m
        m = m.rstrip(".,;:!?)]}>'\"，。；：！？、）】》」』”’")  # 去掉尾部标点（含分享文案里常见的全角标点）
        if not m:
            continue
        ok, stype, info = classify_link(m)
        if ok and stype == "sph":
            m = info  # 使用规范化后的视频号分享链接
            info = None
        if m in seen:
            continue
        seen.add(m)
        found.append({"raw": raw, "type": stype, "url": m, "supported": ok, "reason": info if not ok else None})
    # 兼容：分享文案里链接可能被 URL_RE 截断（例如紧邻全角字符），再对整段文本做一次视频号专属提取
    try:
        from .adapters.sph import extract_sph_url

        sph_url = extract_sph_url(text)
        if sph_url and sph_url not in seen:
            seen.add(sph_url)
            found.append({"raw": sph_url, "type": "sph", "url": sph_url, "supported": True})
    except Exception:
        pass
    # .torrent 文件单独由上传接口处理
    return {
        "count": len(found),
        "links": found,
        "valid": sum(1 for f in found if f["supported"]),
        "unknown": sum(1 for f in found if not f["supported"]),
    }


def magnet_info(magnet: str) -> dict:
    from urllib.parse import urlparse, parse_qs

    u = urlparse(magnet)
    q = parse_qs(u.query)
    btih = (q.get("xt", [""])[0]).split(":")[-1]
    name = q.get("dn", [""])[0]
    return {"btih": btih, "name": name}
