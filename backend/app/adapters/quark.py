# 夸克网盘适配器：分享解析（元数据）与真实下载（转存 → 直链 → 流式下载 → 清理）
#
# 说明：
# - 解析分享页 API 获取文件列表（名称/大小/类型），供勾选；分享根目录为文件夹时会自动递归展开。
# - 真实下载需要登录用户 Cookie（设置页配置，加密存储）：
#     1) 校验登录态（member 接口）；
#     2) 在用户网盘根目录创建独立临时目录（LinkHub临时转存-xxxx，可随时手动删除）；
#     3) 将所选文件逐个转存进临时目录（share/sharepage/save → 轮询 task）；
#     4) 获取转存后文件的下载直链（file/download，直链仅夸克域名，携带 Cookie 下载）；
#     5) 流式写入本地 `.part` 临时文件，完成后原子替换为最终文件；
#     6) 无论成功/失败/取消，finally 中尽力清理网盘临时目录与未完成的本地 .part。
# - 转存会临时占用用户网盘容量（下载完成后即释放），执行前用 member 接口做剩余空间预检。
# - 夸克为闭源 Web 接口，无官方公开 API，存在接口变化风险；
#   本适配器如实返回状态：解析成功 / 需授权 / 空间不足 / 接口异常，绝不伪造成功。
from __future__ import annotations

import os
import re
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx

from ..config import ALLOWED_QUARK_DOMAINS
from ..security import check_url_allowed, sanitize_filename

BASE_API = "https://drive-pc.quark.cn/1/clouddrive"


class QuarkAdapterError(Exception):
    """状态化错误：code in {auth_required, unsupported, api_changed, network, invalid, quota, cancelled}"""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


PAGE_API = f"{BASE_API}/share/sharepage/token"
LIST_API = f"{BASE_API}/share/sharepage/detail"
MEMBER_API = f"{BASE_API}/member"
FILE_API = f"{BASE_API}/file"
SORT_API = f"{BASE_API}/file/sort"
SAVE_API = f"{BASE_API}/share/sharepage/save"
TASK_API = f"{BASE_API}/task"
DOWNLOAD_API = f"{BASE_API}/file/download"
DELETE_API = f"{BASE_API}/file/delete"

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"

PAGE_SIZE = 50  # 列表每页条数
MAX_DEPTH = 6  # 文件夹递归最大深度
MAX_PAGES_PER_DIR = 20  # 单个文件夹最多翻页数（约 1000 条）
MAX_FILES = 1000  # 整个分享最多展开的文件数（防止超大目录拖垮解析）
SAVE_TASK_TIMEOUT = 45.0  # 转存任务轮询超时（秒）

_AUTH_CODES = {41008, 41009, 401, 403, 31001}
_NOT_FOUND_CODES = {41006, 41004, 41005}
_ALREADY_DELETED_CODES = {23004}


def _params() -> dict:
    return {"pr": "ucpro", "fr": "pc"}


def _headers(cookie: str | None = None) -> dict:
    h = {"User-Agent": UA, "Referer": "https://pan.quark.cn/"}
    if cookie:
        h["Cookie"] = cookie
    return h


def _fmt_size(n: float) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}PB"


def parse_share_url(url: str) -> tuple[str, str]:
    """提取 pwd_id 与 passcode。"""
    ok, reason = check_url_allowed(url, ALLOWED_QUARK_DOMAINS)
    if not ok:
        raise QuarkAdapterError("unsupported", reason)
    u = urlparse(url)
    m = re.search(r"/s/([a-zA-Z0-9]+)", u.path)
    if not m:
        raise QuarkAdapterError("invalid", "链接格式错误：未找到分享码（/s/xxx）")
    pwd_id = m.group(1)
    q = parse_qs(u.query)
    passcode = (q.get("pwd", [""])[0]) or ""
    return pwd_id, passcode


def _json_or_none(r: httpx.Response):
    try:
        return r.json()
    except Exception:
        return None


def _ok(data) -> bool:
    return isinstance(data, dict) and data.get("status") in (200, 0)


def _is_quark_host(url: str) -> bool:
    """下载直链必须位于夸克域名（避免 Cookie 被发送到第三方主机）。"""
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return host == "quark.cn" or host.endswith(".quark.cn")


def _raise_api_error(r: httpx.Response, data, what: str) -> None:
    """将夸克接口的非成功响应按语义转换为状态化错误（不吞错、不伪装成功）。"""
    http_status = r.status_code
    if isinstance(data, dict):
        code = data.get("code") if data.get("code") not in (None, 0) else data.get("status")
        msg = str(data.get("message") or "")[:200]
    else:
        code = None
        msg = ""
    if http_status in (401, 403) or code in _AUTH_CODES:
        raise QuarkAdapterError("auth_required", f"{what}失败：登录 Cookie 无效或已过期（{msg or f'HTTP {http_status}'}）")
    if http_status == 404 or code in _NOT_FOUND_CODES:
        raise QuarkAdapterError("invalid", f"{what}失败：内容不存在或已失效（{msg}）")
    raise QuarkAdapterError("api_changed", f"{what}失败（HTTP {http_status}，code={code}）：{msg}")


def classify_token_response(http_status: int, data: dict | None) -> QuarkAdapterError | None:
    """根据 token 接口响应判定错误类型；成功返回 None。

    实测（2026-12-29）：分享不存在时接口返回 HTTP 404 + JSON `{"status":404,"code":41006,"message":"分享不存在"}`。
    旧实现只在 HTTP 200 时解析 JSON，把这类“分享失效”误报为 api_changed（接口变化）。
    """
    if not isinstance(data, dict):
        return QuarkAdapterError("api_changed", f"token 接口返回异常（HTTP {http_status}）")
    status = data.get("status")
    if http_status == 200 and status in (200, 0) and isinstance(data.get("data"), dict) and data["data"].get("stoken"):
        return None
    code = data.get("code") if data.get("code") not in (None, 0) else status
    msg = (data.get("message") or "")[:200]
    if code in _AUTH_CODES or http_status in (401, 403):
        return QuarkAdapterError("auth_required", f"该分享需要提取码或登录 Cookie：{msg}")
    if http_status == 404 or code in _NOT_FOUND_CODES:
        return QuarkAdapterError("invalid", f"分享不存在或已失效：{msg}")
    return QuarkAdapterError("api_changed", f"token 接口返回异常（HTTP {http_status}，code={code}）：{msg}")


def _classify_list_error(http_status: int, data: dict | None) -> QuarkAdapterError:
    if not isinstance(data, dict):
        return QuarkAdapterError("api_changed", f"文件列表接口异常：HTTP {http_status}")
    status = data.get("status")
    code = data.get("code") if data.get("code") not in (None, 0) else status
    msg = (data.get("message") or "")[:200]
    if code in _AUTH_CODES or http_status in (401, 403):
        return QuarkAdapterError("auth_required", f"该分享需要提取码或登录 Cookie：{msg}")
    if http_status == 404 or code in _NOT_FOUND_CODES:
        return QuarkAdapterError("invalid", f"分享不存在或已失效：{msg}")
    return QuarkAdapterError("api_changed", f"文件列表接口异常（HTTP {http_status}，code={code}）：{msg}")


def check_cookie_logged_in(cookie: str | None) -> bool | None:
    """检测已保存 Cookie 是否仍处于登录态（调用需登录的 member 接口）。

    返回 True=已登录，False=未登录/已失效（接口以 guest 身份返回 401），None=未配置或网络异常。
    """
    if not cookie:
        return None
    try:
        with httpx.Client(timeout=10, follow_redirects=True) as client:
            r = client.get(MEMBER_API, params=_params(), headers=_headers(cookie))
            data = _json_or_none(r)
            if r.status_code == 200 and isinstance(data, dict) and data.get("status") in (200, 0):
                return True
            return False
    except Exception:
        return None


def member_capacity(cookie: str) -> dict:
    """查询夸克网盘容量：返回 {total, used, remain}（字节）。"""
    with httpx.Client(timeout=15, follow_redirects=True) as client:
        r = client.get(MEMBER_API, params=_params(), headers=_headers(cookie))
        data = _json_or_none(r)
        if not _ok(data):
            _raise_api_error(r, data, "查询夸克网盘容量")
        d = data.get("data") or {}
        total = int(d.get("total_capacity") or 0)
        used = int(d.get("use_capacity") or 0)
        return {"total": total, "used": used, "remain": max(0, total - used)}


def _file_type(name: str, is_dir: bool) -> str:
    if is_dir:
        return "folder"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    mapping = {
        "mp4": "video", "mkv": "video", "avi": "video", "mov": "video", "flv": "video",
        "mp3": "audio", "flac": "audio", "wav": "audio", "ape": "audio",
        "pdf": "doc", "doc": "doc", "docx": "doc", "xls": "doc", "xlsx": "doc", "ppt": "doc", "pptx": "doc", "txt": "doc",
        "zip": "archive", "rar": "archive", "7z": "archive", "tar": "archive", "gz": "archive",
        "jpg": "image", "jpeg": "image", "png": "image", "gif": "image", "webp": "image",
        "iso": "image", "exe": "app", "apk": "app",
    }
    return mapping.get(ext, "other")


def _fetch_detail_page(client: httpx.Client, headers: dict, pwd_id: str, stoken: str, pdir_fid: str, page: int) -> tuple[list[dict], int | None]:
    r = client.get(
        LIST_API,
        params={
            "pr": "ucpro", "fr": "pc",
            "pwd_id": pwd_id, "stoken": stoken,
            "pdir_fid": pdir_fid, "_page": page, "_size": str(PAGE_SIZE),
            "_fetch_banner": "0", "_fetch_share": "0", "_fetch_total": "1",
            "_sort": "file_type:asc,file_name:asc",
        },
        headers=headers,
    )
    data = _json_or_none(r)
    if not isinstance(data, dict) or data.get("status") not in (200, 0):
        raise _classify_list_error(r.status_code, data)
    d = data.get("data") or {}
    lst = d.get("list") or []
    total = (d.get("metadata") or {}).get("_total")
    return lst, total


def _collect_files(client: httpx.Client, headers: dict, pwd_id: str, stoken: str) -> tuple[list[dict], int, bool]:
    """递归展开分享目录，返回 (可下载文件列表, 文件夹数量, 是否因超限被截断)。

    实测夸克分享常以“根目录只有一个文件夹”的形式存在（如 Ascend to ZERO/Ascend to ZERO.rar），
    若只列根目录会出现“共 1 个文件 · 总大小 0 B 且文件夹不可勾选 → 无法创建任务”的问题。
    每个文件同时记录 parent_fid（分享内所在目录：根目录为 "0"，子目录为文件夹 fid），
    转存接口的 pdir_fid 参数需要它（实测：根目录文件用 "0"，嵌套文件用所在文件夹 fid）。
    """
    files: list[dict] = []
    folder_count = 0
    truncated = False
    seen_dirs: set[str] = set()

    def walk(pdir_fid: str, prefix: str, depth: int) -> None:
        nonlocal folder_count, truncated
        page = 1
        while page <= MAX_PAGES_PER_DIR:
            try:
                lst, total = _fetch_detail_page(client, headers, pwd_id, stoken, pdir_fid, page)
            except QuarkAdapterError as e:
                if depth == 0:
                    raise  # 根目录失败属于整体失败
                # 子目录不可访问（被删除/无权限）：跳过该目录，不影响其余条目
                if e.code in ("invalid", "auth_required"):
                    return
                raise
            if not lst:
                break
            for f in lst:
                name = str(f.get("file_name") or "").strip()
                if not name:
                    continue
                if f.get("dir"):
                    folder_count += 1
                    fid = f.get("fid") or ""
                    if depth < MAX_DEPTH and fid and fid not in seen_dirs and len(files) < MAX_FILES:
                        seen_dirs.add(fid)
                        walk(fid, f"{prefix}{name}/", depth + 1)
                    elif len(files) >= MAX_FILES:
                        truncated = True
                else:
                    if len(files) >= MAX_FILES:
                        truncated = True
                        return
                    files.append({
                        "fid": f.get("fid"),
                        "fid_token": f.get("share_fid_token") or "",
                        "parent_fid": pdir_fid,
                        "name": name,
                        "path": f"{prefix}{name}",
                        "size": int(f.get("size") or 0),
                        "is_dir": False,
                        "type": _file_type(name, False),
                        "updated": f.get("updated_at"),
                    })
            if len(lst) < PAGE_SIZE:
                break
            if total is not None and page * PAGE_SIZE >= int(total or 0):
                break
            page += 1
        else:
            if page > MAX_PAGES_PER_DIR:
                truncated = True

    walk("0", "", 0)
    return files, folder_count, truncated


def probe(url: str, cookie: str | None = None) -> dict:
    """解析分享链接文件列表（元数据，自动展开文件夹）。无 Cookie 时尝试匿名访问。"""
    pwd_id, passcode = parse_share_url(url)
    headers = _headers(cookie)
    try:
        with httpx.Client(timeout=20, follow_redirects=True) as client:
            # 1) 获取 stoken
            r1 = client.post(
                PAGE_API,
                params=_params(),
                json={"pwd_id": pwd_id, "passcode": passcode},
                headers=headers,
            )
            data1 = _json_or_none(r1)
            err = classify_token_response(r1.status_code, data1)
            if err is not None:
                raise err
            stoken = data1["data"].get("stoken")
            share_title = data1["data"].get("title") or ""
            # 2) 递归展开文件列表
            files, folder_count, truncated = _collect_files(client, headers, pwd_id, stoken)
            # 3) 检测 Cookie 登录态（不影响匿名解析结果）
            logged_in = check_cookie_logged_in(cookie) if cookie else None
            total_size = sum(f["size"] for f in files)
            return {
                "pwd_id": pwd_id,
                "share_title": share_title,
                "files": files,
                "file_count": len(files),
                "folder_count": folder_count,
                "total_size": total_size,
                "truncated": truncated,
                "has_cookie": bool(cookie),
                "cookie_logged_in": logged_in,
                "status": "parsed",
            }
    except QuarkAdapterError:
        raise
    except httpx.TimeoutException:
        raise QuarkAdapterError("network", "网络超时，请稍后重试")
    except Exception as e:
        raise QuarkAdapterError("network", f"网络或接口异常：{str(e)[:200]}")


# ====================== 真实下载：转存 → 直链 → 流式下载 → 清理 ======================


def _fetch_share_token(client: httpx.Client, headers: dict, url: str) -> tuple[str, str]:
    """获取分享 stoken（真实下载时重新获取，避免使用过期的 stoken / fid_token）。"""
    pwd_id, passcode = parse_share_url(url)
    r = client.post(PAGE_API, params=_params(), json={"pwd_id": pwd_id, "passcode": passcode}, headers=headers)
    data = _json_or_none(r)
    err = classify_token_response(r.status_code, data)
    if err is not None:
        raise err
    return pwd_id, data["data"].get("stoken")


def create_temp_dir(client: httpx.Client, headers: dict, name: str) -> str:
    """在用户网盘根目录创建临时转存目录，返回目录 fid。"""
    r = client.post(
        FILE_API,
        params=_params(),
        json={"pdir_fid": "0", "file_name": name, "dir_path": "", "dir_init_lock": False},
        headers=headers,
    )
    data = _json_or_none(r)
    d = data.get("data") if isinstance(data, dict) else None
    if not _ok(data) or not isinstance(d, dict) or not d.get("fid"):
        _raise_api_error(r, data, "创建夸克临时转存目录")
    return str(d["fid"])


def list_personal_dir(client: httpx.Client, headers: dict, pdir_fid: str, max_pages: int = 10) -> list[dict]:
    """列个人网盘目录（用于读取临时转存目录内容 / 清理）。"""
    out: list[dict] = []
    for page in range(1, max_pages + 1):
        r = client.get(
            SORT_API,
            params={
                **_params(),
                "pdir_fid": pdir_fid, "_page": page, "_size": str(PAGE_SIZE),
                "_fetch_total": "1", "_fetch_sub_dirs": "1",
                "_sort": "file_type:asc,updated_at:desc",
            },
            headers=headers,
        )
        data = _json_or_none(r)
        if not _ok(data):
            _raise_api_error(r, data, "读取夸克网盘目录")
        d = data.get("data") or {}
        lst = d.get("list") or []
        out.extend(lst)
        total = (d.get("metadata") or {}).get("_total")
        if len(lst) < PAGE_SIZE or (total is not None and page * PAGE_SIZE >= int(total or 0)):
            break
    return out


def _save_one(
    client: httpx.Client,
    headers: dict,
    pwd_id: str,
    stoken: str,
    item: dict,
    to_pdir_fid: str,
    timeout: float = SAVE_TASK_TIMEOUT,
    stop_cb=None,
) -> dict:
    """将分享内单个文件转存到个人网盘目录，返回 save_as（含新 fid）。

    实测（2026-12-29）：share/sharepage/save 请求体字段为
    `fid_list / fid_token_list / to_pdir_fid / pwd_id / stoken / pdir_fid / scene:"link"`，
    旧的 `fids/fids_token` 字段会返回 404 code 41013 转存失败。
    `fid_token`（share_fid_token）每次请求可能变化，调用前须重新展开分享获取。
    """
    body = {
        "fid_list": [item["fid"]],
        "fid_token_list": [item["fid_token"]],
        "to_pdir_fid": to_pdir_fid,
        "pwd_id": pwd_id,
        "stoken": stoken,
        "pdir_fid": item.get("parent_fid") or "0",
        "scene": "link",
    }
    r = client.post(SAVE_API, params=_params(), json=body, headers=headers)
    data = _json_or_none(r)
    if not _ok(data):
        _raise_api_error(r, data, f"转存文件「{item.get('name', '')}」")
    dd = data.get("data") or {}
    task_id = dd.get("task_id")
    save_as = None
    # 优先复用同步返回的 task_resp
    tr = dd.get("task_resp")
    if isinstance(tr, dict):
        trd = tr.get("data") if isinstance(tr.get("data"), dict) else tr
        if isinstance(trd, dict) and trd.get("status") == 2 and isinstance(trd.get("save_as"), dict):
            save_as = trd["save_as"]
    if save_as is None:
        if not task_id:
            raise QuarkAdapterError("api_changed", "转存接口未返回任务号（接口可能已变化）")
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            if stop_cb and stop_cb():
                raise QuarkAdapterError("cancelled", "cancelled")
            r2 = client.get(TASK_API, params={**_params(), "task_id": task_id, "retry_index": 0}, headers=headers)
            d2 = _json_or_none(r2)
            if not _ok(d2):
                _raise_api_error(r2, d2, "查询夸克转存任务")
            td = d2.get("data") or {}
            last = td.get("status")
            if last == 2 and isinstance(td.get("save_as"), dict):
                save_as = td["save_as"]
                break
            if last not in (1, 2):
                break  # 未知/失败状态：退出并如实报错
            time.sleep(0.5)
        if save_as is None:
            raise QuarkAdapterError("api_changed", f"转存任务未在 {int(timeout)} 秒内完成（status={last}），可能转存失败或接口已变化")
    fids = save_as.get("save_as_top_fids") or save_as.get("save_as_select_top_fids") or []
    if not fids:
        raise QuarkAdapterError("api_changed", "转存任务完成但未返回新文件 fid（接口可能已变化）")
    out = dict(save_as)
    out["fid"] = str(fids[0])
    return out


def get_download_urls(client: httpx.Client, headers: dict, fids: list[str]) -> dict[str, dict]:
    """获取个人网盘文件的下载直链：返回 {fid: {fid, file_name, size, download_url}}。"""
    r = client.post(DOWNLOAD_API, params=_params(), json={"fids": [str(f) for f in fids]}, headers=headers)
    data = _json_or_none(r)
    if not _ok(data):
        _raise_api_error(r, data, "获取夸克下载直链")
    out: dict[str, dict] = {}
    arr = data.get("data") or []
    if isinstance(arr, list):
        for it in arr:
            if isinstance(it, dict) and it.get("fid") and it.get("download_url"):
                out[str(it["fid"])] = it
    return out


def delete_personal_items(client: httpx.Client, headers: dict, fids: list[str]) -> list[str]:
    """删除个人网盘条目（容错：已删除等错误不抛出）。返回成功提交删除的 fid 列表。"""
    fids = [str(f) for f in fids if f]
    if not fids:
        return []
    try:
        r = client.post(
            DELETE_API,
            params=_params(),
            json={"action_type": 2, "filelist": fids, "exclude_fids": []},
            headers=headers,
        )
        data = _json_or_none(r)
        if _ok(data):
            return fids
    except Exception:
        pass
    return []


def cleanup_temp_dir(client: httpx.Client, headers: dict, temp_fid: str) -> tuple[int, bool]:
    """删除临时转存目录内的文件与目录本身（尽力而为，不抛出异常）。返回 (已删除条目数, 目录是否删除成功)。"""
    removed = 0
    items: list[dict] = []
    try:
        items = list_personal_dir(client, headers, temp_fid, max_pages=5)
    except Exception:
        items = []
    fids = [str(it.get("fid")) for it in items if isinstance(it, dict) and it.get("fid")]
    if fids:
        removed += len(delete_personal_items(client, headers, fids))
        time.sleep(0.5)  # 等待异步删除生效，避免目录非空导致删除失败
    dir_ok = False
    for _attempt in range(3):
        try:
            r = client.post(
                DELETE_API,
                params=_params(),
                json={"action_type": 2, "filelist": [temp_fid], "exclude_fids": []},
                headers=headers,
            )
            data = _json_or_none(r)
            if _ok(data):
                dir_ok = True
                removed += 1
                break
            if isinstance(data, dict) and data.get("code") in _ALREADY_DELETED_CODES:
                dir_ok = True
                break
        except Exception:
            pass
        time.sleep(0.5)
    return removed, dir_ok


def cleanup_temp_dir_by_fid(cookie: str | None, temp_fid: str | None) -> bool:
    """独立清理指定临时转存目录（用于上次运行遗留的临时目录、取消后的兜底清理）。"""
    if not cookie or not temp_fid:
        return False
    try:
        with httpx.Client(timeout=15, follow_redirects=True) as cl:
            _removed, ok = cleanup_temp_dir(cl, _headers(cookie), str(temp_fid))
            return ok
    except Exception:
        return False


def _unique_local_name(name: str, used: set[str]) -> str:
    """生成不与本次任务其他文件冲突的本地文件名（不区分大小写去重）。"""
    base = sanitize_filename(name or "unnamed")
    cand = base
    if cand.lower() in used:
        p = Path(base)
        stem, suffix = p.stem, p.suffix
        i = 2
        while True:
            cand = f"{stem} ({i}){suffix}"
            if cand.lower() not in used:
                break
            i += 1
    used.add(cand.lower())
    return cand


def _stream_download(
    url: str,
    cookie: str,
    part_path: Path,
    stop_cb=None,
    speed_limit_bps: int = 0,
    progress_cb=None,
    max_retries: int = 1,
) -> int:
    """携带 Cookie 流式下载直链到 `.part` 文件，返回已写入字节数。网络抖动自动重试一次。"""
    headers = _headers(cookie)
    headers["Referer"] = "https://pan.quark.cn/"
    attempt = 0
    while True:
        attempt += 1
        got = 0
        try:
            with httpx.Client(timeout=httpx.Timeout(20.0, read=60.0), follow_redirects=True) as cl:
                with cl.stream("GET", url, headers=headers) as r:
                    if r.status_code != 200:
                        if r.status_code in (401, 403):
                            raise QuarkAdapterError("auth_required", f"下载直链被拒绝（HTTP {r.status_code}）：Cookie 可能已失效或直链已过期，请重新获取 Cookie 后重试")
                        if r.status_code == 404:
                            raise QuarkAdapterError("invalid", "下载直链不存在或已过期（HTTP 404）")
                        raise QuarkAdapterError("network", f"下载直链返回 HTTP {r.status_code}")
                    clen = r.headers.get("content-length")
                    total = int(clen) if clen and str(clen).isdigit() else 0
                    started = time.monotonic()
                    last_emit = 0.0
                    with open(part_path, "wb") as fp:
                        for chunk in r.iter_bytes(64 * 1024):
                            if stop_cb and stop_cb():
                                raise QuarkAdapterError("cancelled", "cancelled")
                            if not chunk:
                                continue
                            fp.write(chunk)
                            got += len(chunk)
                            if speed_limit_bps and speed_limit_bps > 0:
                                elapsed = time.monotonic() - started
                                expect = got / speed_limit_bps
                                if expect > elapsed:
                                    time.sleep(min(expect - elapsed, 1.0))
                            now = time.monotonic()
                            if progress_cb and now - last_emit >= 0.3:
                                last_emit = now
                                el = max(now - started, 0.001)
                                progress_cb(got, total, got / el)
            return got
        except QuarkAdapterError:
            try:
                if part_path.exists():
                    part_path.unlink()
            except Exception:
                pass
            raise
        except (httpx.TimeoutException, httpx.TransportError) as e:
            try:
                if part_path.exists():
                    part_path.unlink()
            except Exception:
                pass
            if attempt <= max_retries and not (stop_cb and stop_cb()):
                time.sleep(1.0)
                continue
            raise QuarkAdapterError("network", f"下载中断：{type(e).__name__} {str(e)[:150]}")
        except OSError as e:
            try:
                if part_path.exists():
                    part_path.unlink()
            except Exception:
                pass
            raise QuarkAdapterError("network", f"写入本地文件失败：{str(e)[:150]}")


def download_share(
    url: str,
    fids: list[str],
    cookie: str | None,
    download_dir: str | Path,
    progress_cb=None,
    stop_cb=None,
    speed_limit_kbps: int = 0,
    track_cb=None,
    temp_dir_cb=None,
    share_title: str = "",
    plan_cb=None,
) -> list[Path]:
    """真实下载夸克分享内所选文件（转存到网盘临时目录 → 下载直链 → 本地保存 → 清理临时目录）。

    回调：
    - progress_cb(done_bytes, total_bytes, speed_bps, current_file_name)：总进度（跨文件累计）
    - stop_cb() -> bool：返回 True 时尽快中止（暂停/取消），抛出 code="cancelled" 的错误
    - track_cb(path)：文件目标路径确定时回调（供取消任务时精确清理本地文件）
    - temp_dir_cb(fid, cleared=False)：临时目录创建后回调（cleared=False），清理成功后回调（cleared=True，携带被清理的 fid）
    - plan_cb(chosen)：文件清单确认后回调，chosen 为 [{"name", "size", "fid"}]（供任务详情展示每文件进度）

    返回本地已完成的文件路径列表（绝对路径）。任何失败都会抛出 QuarkAdapterError，绝不伪造成功。
    """
    if not cookie:
        raise QuarkAdapterError("auth_required", "未配置夸克 Cookie：请到「设置 → 夸克 Cookie」按教程粘贴登录后的 Cookie 后再重试")
    want = [str(x) for x in (fids or []) if x]
    if not want:
        raise QuarkAdapterError("invalid", "任务缺少待下载文件列表（file_fids），请重新解析分享后创建任务")

    out_dir = Path(download_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_dir_resolved = out_dir.resolve()
    produced: list[Path] = []
    parts: list[Path] = []
    temp_fid: str | None = None
    headers = _headers(cookie)

    def stopped() -> bool:
        return bool(stop_cb and stop_cb())

    def _cancel() -> None:
        raise QuarkAdapterError("cancelled", "cancelled")

    client = httpx.Client(timeout=httpx.Timeout(20.0, read=60.0), follow_redirects=True)
    try:
        # 1) 登录态校验（明确区分「未登录/过期」与「接口异常」）
        logged = check_cookie_logged_in(cookie)
        if logged is False:
            raise QuarkAdapterError("auth_required", "已保存的夸克 Cookie 不是有效登录态（可能已过期或被风控）：请到「设置 → 夸克 Cookie」重新获取并覆盖保存后重试")
        if logged is None:
            raise QuarkAdapterError("network", "无法连接夸克接口（网络异常），请稍后重试")
        if stopped():
            _cancel()

        # 2) 重新获取分享 stoken，并重新展开文件（share_fid_token 每次请求可能变化，不能复用解析阶段的值）
        pwd_id, stoken = _fetch_share_token(client, headers, url)
        files, _folder_count, _truncated = _collect_files(client, headers, pwd_id, stoken)
        by_fid = {str(f.get("fid")): f for f in files}
        chosen: list[dict] = []
        for fid in want:
            f = by_fid.get(fid)
            if f is None:
                raise QuarkAdapterError("invalid", f"分享内未找到所选文件（fid={fid[:12]}…），可能分享内容已变更，请重新解析后创建任务")
            if not f.get("fid_token"):
                raise QuarkAdapterError("api_changed", f"文件「{f.get('name', '')}」缺少分享令牌（share_fid_token），接口可能已变化")
            chosen.append(f)
        if stopped():
            _cancel()
        total_bytes = sum(int(f.get("size") or 0) for f in chosen)
        if plan_cb:
            try:
                plan_cb([{"name": str(f.get("name") or ""), "size": int(f.get("size") or 0), "fid": str(f.get("fid") or "")} for f in chosen])
            except Exception:
                pass

        # 3) 网盘剩余容量预检（转存会临时占用用户网盘空间，完成后立即清理）
        cap = member_capacity(cookie)
        if total_bytes > 0 and cap["remain"] < total_bytes:
            raise QuarkAdapterError(
                "quota",
                f"夸克网盘剩余空间不足：下载前需临时转存 {_fmt_size(total_bytes)}，当前剩余 {_fmt_size(cap['remain'])}（总容量 {_fmt_size(cap['total'])}）。"
                "请清理网盘空间后重试，或取消勾选部分文件",
            )

        # 4) 创建独立临时转存目录（名称带随机后缀，避免并发任务互相干扰；可随时手动删除）
        suffix = re.sub(r"[^0-9A-Za-z]", "", share_title or "")[:10]
        temp_name = f"LinkHub临时转存-{suffix + '-' if suffix else ''}{uuid.uuid4().hex[:8]}"
        temp_fid = create_temp_dir(client, headers, temp_name)
        if temp_dir_cb:
            try:
                temp_dir_cb(temp_fid)
            except Exception:
                pass
        if stopped():
            _cancel()

        # 5) 逐文件：转存 → 取直链 → 流式下载 → 原子替换
        done_before = 0
        used_names: set[str] = set()
        limit_bps = int(speed_limit_kbps or 0) * 1024
        for f in chosen:
            if stopped():
                _cancel()
            fname = str(f.get("name") or "unnamed")
            fsize = int(f.get("size") or 0)
            if progress_cb:
                progress_cb(done_before, total_bytes, 0.0, fname)

            save_as = _save_one(
                client,
                headers,
                pwd_id,
                stoken,
                {"fid": f["fid"], "fid_token": f["fid_token"], "parent_fid": f.get("parent_fid") or "0", "name": fname},
                temp_fid,
                stop_cb=stop_cb,
            )
            new_fid = save_as["fid"]
            if stopped():
                _cancel()

            url_map = get_download_urls(client, headers, [new_fid])
            info = url_map.get(new_fid)
            if not info or not info.get("download_url"):
                raise QuarkAdapterError("api_changed", f"未获取到文件「{fname}」的下载直链（接口可能已变化）")
            dl_url = str(info["download_url"])
            if not _is_quark_host(dl_url):
                # 安全：直链将携带 Cookie 请求，必须确认是夸克域名，防止 Cookie 外泄
                raise QuarkAdapterError("api_changed", "下载直链域名异常（非夸克域名），已拒绝访问")
            size = int(info.get("size") or fsize or 0)

            safe_name = _unique_local_name(fname, used_names)
            dest = (out_dir / safe_name).resolve()
            if out_dir_resolved not in dest.parents:
                raise QuarkAdapterError("invalid", "文件名非法（疑似路径穿越），已拒绝写入")
            if track_cb:
                try:
                    track_cb(dest)
                except Exception:
                    pass

            # 已完整存在（如暂停后继续）：跳过重复下载
            if dest.exists() and size > 0 and dest.stat().st_size == size:
                produced.append(dest)
                done_before += size
                if progress_cb:
                    progress_cb(done_before, total_bytes, 0.0, fname)
                continue

            part = Path(str(dest) + ".part")
            parts.append(part)

            def _on_prog(n: int, _tot: int, sp: float, _db: int = done_before, _name: str = fname) -> None:
                if progress_cb:
                    progress_cb(_db + n, total_bytes, sp, _name)

            got = _stream_download(
                dl_url,
                cookie,
                part,
                stop_cb=stop_cb,
                speed_limit_bps=limit_bps,
                progress_cb=_on_prog if progress_cb else None,
            )
            if size > 0 and got != size:
                raise QuarkAdapterError("network", f"文件「{fname}」下载不完整：期望 {size} 字节，实际 {got} 字节，请重试")
            os.replace(part, dest)
            if part in parts:
                parts.remove(part)
            produced.append(dest)
            done_before += size or got
            if progress_cb:
                progress_cb(done_before, total_bytes, 0.0, fname)

        if progress_cb:
            progress_cb(total_bytes, total_bytes, 0.0, str(chosen[-1].get("name") or "") if chosen else "")
        return produced
    except QuarkAdapterError:
        raise
    except httpx.TimeoutException:
        raise QuarkAdapterError("network", "访问夸克接口超时，请检查网络后重试")
    except httpx.HTTPError as e:
        raise QuarkAdapterError("network", f"访问夸克接口异常：{str(e)[:200]}")
    except OSError as e:
        raise QuarkAdapterError("network", f"本地文件写入失败：{str(e)[:200]}")
    finally:
        # 清理未完成的本地 .part
        for p in list(parts):
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass
        # 尽力清理网盘临时转存（成功/失败/取消都清理，避免占用用户网盘空间）
        if temp_fid:
            dir_ok = False
            try:
                _removed, dir_ok = cleanup_temp_dir(client, headers, temp_fid)
            except Exception:
                dir_ok = False
            if dir_ok and temp_dir_cb:
                try:
                    temp_dir_cb(temp_fid, cleared=True)
                except Exception:
                    pass
        try:
            client.close()
        except Exception:
            pass
