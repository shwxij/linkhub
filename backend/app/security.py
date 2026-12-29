# 安全模块：bcrypt 哈希、会话 token、Cookie 加密（Fernet，密钥落盘限制权限）
from __future__ import annotations

import base64
import hashlib
import ipaddress
import os
import secrets
import socket
from urllib.parse import urlparse

from cryptography.fernet import Fernet

from .config import DATA_DIR

# ---------- bcrypt ----------
from passlib.context import CryptContext

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto", bcrypt__min_rounds=12)


def hash_password(raw: str) -> str:
    return pwd_context.hash(raw)


def verify_password(raw: str, hashed: str) -> bool:
    try:
        return pwd_context.verify(raw, hashed)
    except Exception:
        return False


# ---------- 会话 token ----------
def new_token() -> str:
    return secrets.token_hex(32)


# ---------- Cookie 加密 ----------
_KEY_FILE = DATA_DIR / ".secret_key"


def _load_or_create_key() -> bytes:
    if _KEY_FILE.exists():
        return _KEY_FILE.read_bytes()
    key = Fernet.generate_key()
    _KEY_FILE.write_bytes(key)
    try:
        os.chmod(_KEY_FILE, 0o600)
    except Exception:
        pass  # Windows 权限模型不同，尽力而为
    return key


_fernet = Fernet(_load_or_create_key())


def encrypt_secret(plain: str) -> str:
    return _fernet.encrypt(plain.encode("utf-8")).decode("ascii")


def decrypt_secret(token: str) -> str:
    """解密 Cookie；若密文由其他环境的密钥加密（如数据库迁移到云后 .secret_key 不同）则返回空串，调用方按「未配置 Cookie」处理。"""
    try:
        return _fernet.decrypt(token.encode("ascii")).decode("utf-8")
    except Exception:
        return ""


def _decrypt_ok(token: str) -> bool:
    try:
        _fernet.decrypt(token.encode("ascii"))
        return True
    except Exception:
        return False


def mask_secret(plain: str) -> str:
    """脱敏展示：仅保留前 6 后 4 字符。"""
    if not plain:
        return ""
    if len(plain) <= 12:
        return "*" * len(plain)
    return f"{plain[:6]}...{plain[-4:]} (共{len(plain)}字符)"


# ---------- URL 安全校验 ----------
def _ip_is_internal(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
        return addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved
    except ValueError:
        return True


def check_url_allowed(url: str, allowed_domains: set[str]) -> tuple[bool, str]:
    """校验 URL：域名白名单 + 禁止内网/回环地址。返回 (ok, reason)。"""
    try:
        u = urlparse(url)
    except Exception:
        return False, "URL 无法解析"
    if u.scheme not in ("http", "https"):
        return False, f"不支持的协议 {u.scheme}"
    host = (u.hostname or "").lower()
    if not host:
        return False, "缺少主机名"
    # 域名白名单（精确匹配或子域）
    domain_ok = any(
        host == d or (host.endswith("." + d) and not d.startswith("www.")) or (d.startswith("www.") and host == d[4:])
        for d in allowed_domains
    )
    if not domain_ok:
        return False, f"域名不在支持列表: {host}"
    # 解析 IP 检查内网/回环
    if not _is_domain_literal(host):
        try:
            infos = socket.getaddrinfo(host, None)
        except Exception:
            return False, "域名解析失败"
        seen = set()
        for info in infos:
            ip = info[4][0]
            if ip in seen:
                continue
            seen.add(ip)
            if _ip_is_internal(ip):
                return False, f"禁止访问内网/回环地址 ({ip})"
    else:
        if _ip_is_internal(host.strip("[]")):
            return False, "禁止访问内网/回环地址"
    return True, "ok"


def _is_domain_literal(host: str) -> bool:
    import re

    return bool(re.match(r"^\d{1,3}(\.\d{1,3}){3}$", host)) or (host.startswith("[") and host.endswith("]"))


# ---------- 文件名清理 ----------
ILLEGAL_FILENAME_CHARS = '<>:"/\\|?*\x00-\x1f'


def sanitize_filename(name: str, max_len: int = 180) -> str:
    cleaned = "".join(c if c not in ILLEGAL_FILENAME_CHARS and (c.isprintable()) else "_" for c in name)
    cleaned = cleaned.strip(" .")
    if not cleaned:
        cleaned = "unnamed"
    # Windows 保留名
    import re

    stem = re.split(r"[.]", cleaned)[0].upper()
    if stem in {"CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9", "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"}:
        cleaned = "_" + cleaned
    return cleaned[:max_len]


def resolve_safe_path(root: str | bytes, rel: str) -> "Path":
    """路径穿越防护：解析后的绝对路径必须位于 root 内。"""
    from pathlib import Path

    root_p = Path(root).resolve()
    target = (root_p / rel).resolve()
    if target == root_p or root_p in target.parents:
        return target
    raise ValueError("非法路径（路径穿越）")
