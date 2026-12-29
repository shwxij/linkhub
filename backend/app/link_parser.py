# 链接提取与分类：B站 / 夸克 / 磁力
from __future__ import annotations

import re

MAGNET_RE = re.compile(r"magnet:\?xt=urn:btih:[0-9a-fA-F]{32,40}[^\s\"'<>]*", re.IGNORECASE)
URL_RE = re.compile(r"https?://[^\s\"'<>（）()\[\]{}，。、]+", re.IGNORECASE)

BILI_HOSTS = ("bilibili.com", "www.bilibili.com", "m.bilibili.com", "b23.tv")
QUARK_HOSTS = ("pan.quark.cn",)


def classify_link(url: str) -> tuple[bool, str, str]:
    """返回 (is_supported, source_type, normalized_url_or_reason)。"""
    from urllib.parse import urlparse, parse_qs

    u = urlparse(url)
    host = (u.hostname or "").lower()
    if host in BILI_HOSTS or host.endswith(".bilibili.com"):
        return True, "bilibili", url
    if host in QUARK_HOSTS:
        # 规范化：去掉查询串中多余参数但保留 pwd
        return True, "quark", url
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
        m = m.rstrip(".,;，。；")  # 去掉尾部标点
        if m in seen:
            continue
        ok, stype, info = classify_link(m)
        seen.add(m)
        found.append({"raw": m, "type": stype, "url": m, "supported": ok, "reason": info if not ok else None})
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
