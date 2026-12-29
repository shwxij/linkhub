# Cookie 统一解析：用户个人 Cookie 优先；未配置时可回退到「共享平台 Cookie」（由超管在设置页开启并提供）

# 设计说明：
# - 普通用户注册后默认没有 B站/夸克 Cookie，B站解析会触发 412 风控、夸克下载缺少鉴权；
#   为「别的用户点链接也能用」，超级管理员可提供一份平台共享 Cookie（加密存储），开启「允许普通用户使用平台共享 Cookie」。
# - 用户自己的 Cookie 永远优先（隐私与个性化清晰度）；共享 Cookie 只在用户未配置且开关开启时使用。
# - 共享 Cookie 的明文不会下发到前端；设置接口仅返回「是否已启用」与脱敏片段。
from __future__ import annotations

import json

from .config import SessionLocal
from .models import Setting, User
from .security import _decrypt_ok, decrypt_secret, encrypt_secret

PLATFORM_COOKIES_KEY = "cookies"          # 与 settings.py 共用同一 JSON 键空间
SHARE_FLAG_KEY = "share_platform_cookies"  # settings 表键：{"enabled": bool}
SHARED_KEYS = ("bili:shared", "quark:shared")


def _session(factory=None):
    """返回会话工厂：默认 config.SessionLocal；调度器等可注入自身会话工厂（便于测试/多实例）。"""
    if factory is not None:
        return factory()
    from .config import SessionLocal

    return SessionLocal()


def _load_cookies(factory=None) -> dict:
    from .models import Setting

    with _session(factory) as s:
        obj = s.get(Setting, PLATFORM_COOKIES_KEY)
        return json.loads(obj.value) if obj else {}


def _save_cookies(cookies: dict, factory=None) -> None:
    from .models import Setting

    with _session(factory) as s:
        obj = s.get(Setting, PLATFORM_COOKIES_KEY)
        if obj:
            obj.value = json.dumps(cookies, ensure_ascii=False)
        else:
            s.add(Setting(key=PLATFORM_COOKIES_KEY, value=json.dumps(cookies, ensure_ascii=False)))
        s.commit()


def is_shared_enabled(factory=None) -> bool:
    """超管是否开启「普通用户可使用平台共享 Cookie」。"""
    with _session(factory) as s:
        obj = s.get(Setting, SHARE_FLAG_KEY)
        if not obj:
            return False
        try:
            return bool(json.loads(obj.value or "{}").get("enabled"))
        except Exception:
            return False


def set_shared_enabled(flag: bool) -> None:
    with SessionLocal() as s:
        obj = s.get(Setting, SHARE_FLAG_KEY)
        if obj:
            obj.value = json.dumps({"enabled": bool(flag)})
        else:
            s.add(Setting(key=SHARE_FLAG_KEY, value=json.dumps({"enabled": bool(flag)})))
        s.commit()


def get_platform_cookie_enc(kind: str) -> str | None:
    cookies = _load_cookies()
    return cookies.get(f"{kind}:shared")


def set_platform_cookie(kind: str, plain: str) -> None:
    cookies = _load_cookies()
    cookies[f"{kind}:shared"] = encrypt_secret(plain)
    _save_cookies(cookies)


def clear_platform_cookie(kind: str) -> bool:
    cookies = _load_cookies()
    key = f"{kind}:shared"
    if key in cookies:
        del cookies[key]
        _save_cookies(cookies)
        return True
    return False


def platform_cookie_status(kind: str) -> dict:
    """平台共享 Cookie 状态（脱敏，不返回明文）。"""
    enc = get_platform_cookie_enc(kind)
    ok = bool(enc) and _decrypt_ok(enc)
    return {"has": ok, "masked": _mask(decrypt_secret(enc)) if ok else ""}


def _mask(plain: str) -> str:
    if not plain:
        return ""
    if len(plain) <= 12:
        return "*" * len(plain)
    return f"{plain[:6]}...{plain[-4:]} (共{len(plain)}字符)"


def resolve_cookie(kind: str, user: User | None = None, factory=None) -> tuple[str | None, str]:
    """解析当前请求应使用的 Cookie。

    返回 (plain, source)，source ∈ {"user", "shared", "none"}。
    规则：
      1) 用户本人配置了 Cookie（且可解密）→ 用本人的；
      2) 否则，若用户不是超管且超管开启了共享开关、平台共享 Cookie 存在 → 用共享的；
      3) 否则 None。
    超管未配置个人 Cookie 时也可使用自己设置的平台共享 Cookie（方便先配共享再测试）。
    """
    cookies = _load_cookies(factory)
    if user is not None:
        enc = cookies.get(f"{kind}:{user.id}")
        if enc and _decrypt_ok(enc):
            plain = decrypt_secret(enc)
            if plain:
                return plain, "user"
    # 回退到平台共享 Cookie：仅当开关开启或请求者就是超管本人
    enc_shared = cookies.get(f"{kind}:shared")
    if enc_shared and _decrypt_ok(enc_shared):
        is_admin = bool(user is not None and getattr(user, "role", None) is not None and user.role.code == "super_admin")
        if is_admin or is_shared_enabled(factory):
            plain = decrypt_secret(enc_shared)
            if plain:
                return plain, "shared"
    return None, "none"


def resolve_cookie_for_user_id(kind: str, user_id: int | None, factory=None) -> str | None:
    """调度器线程使用：按任务创建者 user_id 解析 Cookie（无 DB 会话时打开临时会话）。"""
    if user_id is None:
        return None
    with _session(factory) as s:
        u = s.get(User, user_id)
        if u is None:
            return None
        plain, _ = resolve_cookie(kind, u, factory=factory)
        return plain
