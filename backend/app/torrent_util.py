# .torrent 文件解析工具（纯 Python bencode，仅取 infoHash）
from __future__ import annotations

import hashlib
from pathlib import Path


def _bdecode(data: bytes, idx: int = 0):
    """最小 bencode 解码器，返回 (value, next_idx)。"""
    c = data[idx : idx + 1]
    if c == b"d":
        idx += 1
        d = {}
        while data[idx : idx + 1] != b"e":
            k, idx = _bdecode(data, idx)
            v, idx = _bdecode(data, idx)
            d[k] = v
        return d, idx + 1
    if c == b"l":
        idx += 1
        lst = []
        while data[idx : idx + 1] != b"e":
            v, idx = _bdecode(data, idx)
            lst.append(v)
        return lst, idx + 1
    if c == b"i":
        end = data.index(b"e", idx)
        return int(data[idx + 1 : end]), end + 1
    # byte string: <len>:<bytes>
    colon = data.index(b":", idx)
    n = int(data[idx:colon])
    start = colon + 1
    return data[start : start + n], start + n


def torrent_infohash(path: str | Path) -> str:
    """解析 .torrent 的 info 字段并计算 SHA1 infoHash（hex）。"""
    raw = Path(path).read_bytes()
    if not raw.startswith(b"d"):
        raise ValueError("不是有效的 torrent 文件（bencode 字典缺失）")
    # 找到顶层 info 键的原始字节区间：顶层字典内查找 b"4:info"
    marker = b"4:info"
    # 顶层键均以长度前缀出现，4:info 只会作为顶层键出现一次
    pos = raw.find(marker)
    if pos < 0:
        raise ValueError("torrent 缺少 info 字段")
    val_start = pos + len(marker)
    # 从 val_start 起解出一个 bencode 值，结束位置即 info 字段的结束
    _, end = _bdecode(raw, val_start)
    info_bytes = raw[val_start:end]
    return hashlib.sha1(info_bytes).hexdigest()


def torrent_name(path: str | Path) -> str:
    raw = Path(path).read_bytes()
    d, _ = _bdecode(raw, 0)
    info = d.get(b"info", {})
    name = info.get(b"name", b"")
    return name.decode("utf-8", "replace") if isinstance(name, bytes) else ""
