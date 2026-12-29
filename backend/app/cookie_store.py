# Cookie 统一解析：用户个人 Cookie 优先；未配置时可回退到「平台共享 Cookie」（由超管在设置页配置与开关）
#
# 设计说明：
# - 普通用户注册后默认没有各平台 Cookie（B站解析会触发 412 风控、夸克下载缺少鉴权、视频号无法取直链），
#   为「别的用户点链接也能用」，超级管理员可为 B站 / 夸克 / 抖音 / 视频号 分别提供一份平台共享 Cookie（Fernet 加密存储），
#   并分别开关「是否共享给全部用户」（另有总开关 share_platform_cookies，关闭后全部失效）。
# - 用户自己的 Cookie 永远优先（隐私与个性化清晰度）；共享 Cookie 只在用户未配置且总开关 + 对应平台开关开启时使用。
# - 共享 Cookie 的明文不会下发到前端；设置接口仅返回「是否已配置 / 是否共享」与脱敏片段。
from __future__ import annotations

import json

from .config import SessionLocal
from .models import Setting, User
from .security import _decrypt_ok, decrypt_secret, encrypt_secret

PLATFORM_COOKIES_KEY = "cookies"          # 与 settings.py 共用同一 JSON 键空间
SHARE_FLAG_KEY = "share_platform_cookies"  # settings 表键：{"enabled": bool, "kinds": {"bili": bool, ...}}
COOKIE_KINDS = ("bili", "quark", "douyin", "wechat")
SHARED_KEYS = tuple(f"{k}:shared" for k in COOKIE_KINDS)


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
        try:
            d = json.loads(obj.value) if obj else {}
        except Exception:
            d = {}
        return d if isinstance(d, dict) else {}


def _save_cookies(cookies: dict, factory=None) -> None:
    from .models import Setting

    with _session(factory) as s:
        obj = s.get(Setting, PLATFORM_COOKIES_KEY)
        if obj:
            obj.value = json.dumps(cookies, ensure_ascii=False)
        else:
            s.add(Setting(key=PLATFORM_COOKIES_KEY, value=json.dumps(cookies, ensure_ascii=False)))
        s.commit()


def _load_share_flag(factory=None) -> dict:
    from .models import Setting

    with _session(factory) as s:
        obj = s.get(Setting, SHARE_FLAG_KEY)
        if not obj:
            return {"enabled": False, "kinds": {}}
        try:
            d = json.loads(obj.value or "{}")
        except Exception:
            d = {}
        if not isinstance(d, dict):
            d = {}
        kinds = d.get("kinds") if isinstance(d.get("kinds"), dict) else {}
        return {"enabled": bool(d.get("enabled")), "kinds": {str(k): bool(v) for k, v in kinds.items() if str(k) in COOKIE_KINDS}}


def is_shared_enabled(factory=None, kind: str | None = None) -> bool:
    """是否开启「普通用户可使用平台共享 Cookie」。

    - kind=None：总开关 share_platform_cookies；
    - kind 指定平台：总开关开启 且 该平台未单独关闭（缺省视为与总开关一致，即开启）。
    """
    st = _load_share_flag(factory)
    if not st["enabled"]:
        return False
    if kind is None:
        return True
    return bool(st["kinds"].get(kind, True))


def set_shared_enabled(flag: bool, kind: str | None = None, factory=None) -> None:
    """设置总开关（kind=None）或单个平台的共享开关。

    - 总开关切换时同时清空各平台单独开关（恢复「全部跟随总开关」）；
    - 单独平台开关只影响该平台，总开关仍为总闸。
    """
    if kind is not None and kind not in COOKIE_KINDS:
        raise ValueError(f"unsupported cookie kind: {kind}")
    with _session(factory) as s:
        obj = s.get(Setting, SHARE_FLAG_KEY)
        try:
            st = json.loads(obj.value) if obj else {}
        except Exception:
            st = {}
        if not isinstance(st, dict):
            st = {}
        kinds = st.get("kinds") if isinstance(st.get("kinds"), dict) else {}
        kinds = {str(k): bool(v) for k, v in kinds.items() if str(k) in COOKIE_KINDS}
        if kind is None:
            st = {"enabled": bool(flag), "kinds": {}}
        else:
            kinds[kind] = bool(flag)
            st["kinds"] = kinds
            st.setdefault("enabled", True)
        value = json.dumps({"enabled": bool(st.get("enabled")), "kinds": st.get("kinds") or {}})
        if obj:
            obj.value = value
        else:
            s.add(Setting(key=SHARE_FLAG_KEY, value=value))
        s.commit()


def get_platform_cookie_enc(kind: str, factory=None) -> str | None:
    if kind not in COOKIE_KINDS:
        return None
    cookies = _load_cookies(factory)
    return cookies.get(f"{kind}:shared")


def set_platform_cookie(kind: str, plain: str) -> None:
    if kind not in COOKIE_KINDS:
        raise ValueError(f"unsupported cookie kind: {kind}")
    cookies = _load_cookies()
    cookies[f"{kind}:shared"] = encrypt_secret(plain)
    _save_cookies(cookies)


def clear_platform_cookie(kind: str) -> bool:
    if kind not in COOKIE_KINDS:
        return False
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
      2) 否则，共享 Cookie 存在且可解密，且满足下列之一 → 用共享的：
         a) 请求者是超级管理员本人（未见个人 Cookie 时用自己配置的共享 Cookie，方便先配共享再测试）；
         b) 总开关开启 且 该平台共享开关开启（默认跟随总开关）；
      3) 否则 (None, "none")。
    """
    if kind not in COOKIE_KINDS:
        return None, "none"
    cookies = _load_cookies(factory)
    if user is not None:
        enc = cookies.get(f"{kind}:{user.id}")
        if enc and _decrypt_ok(enc):
            plain = decrypt_secret(enc)
            if plain:
                return plain, "user"
    # 回退到平台共享 Cookie：仅当总开关开启（且该平台开关开启），或请求者就是超管本人
    enc_shared = cookies.get(f"{kind}:shared")
    if enc_shared and _decrypt_ok(enc_shared):
        is_admin = bool(user is not None and getattr(user, "role", None) is not None and user.role.code == "super_admin")
        if is_admin or (is_shared_enabled(factory, None) and is_shared_enabled(factory, kind)):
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
