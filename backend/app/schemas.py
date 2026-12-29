# Pydantic 模型（请求/响应）
from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field


class LoginReq(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class RegisterReq(BaseModel):
    """自助注册：仅可创建普通用户；用户名/密码规则在路由内统一校验并返回中文提示。"""

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)
    nickname: str | None = Field(default=None, max_length=64)


class ChangePwdReq(BaseModel):
    old_password: str
    new_password: str = Field(min_length=8, max_length=64)


class ParseReq(BaseModel):
    text: str = Field(min_length=1, max_length=20000)


class ParseConfirmReq(BaseModel):
    source_type: str
    source_url: str
    title: str | None = None
    options: dict = {}


class UserCreateReq(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=8, max_length=64)
    nickname: str | None = None
    role_code: str = "user"


class UserUpdateReq(BaseModel):
    nickname: str | None = None
    role_code: str | None = None
    is_active: bool | None = None


class ResetPwdReq(BaseModel):
    new_password: str = Field(min_length=8, max_length=64)


class SettingsUpdateReq(BaseModel):
    download_root: str | None = None
    max_concurrent: int | None = Field(default=None, ge=1, le=10)
    speed_limit_per_task: int | None = Field(default=None, ge=0)  # KB/s，0=不限
    retention_days: int | None = Field(default=None, ge=1, le=3650)
    bili_cookie: str | None = None  # 写入时明文，存储加密
    quark_cookie: str | None = None
    douyin_cookie: str | None = None
    wechat_cookie: str | None = None  # 视频号 Cookie（腾讯元宝 yuanbao.tencent.com 登录 Cookie），按用户保存
    # 平台共享 Cookie（仅超管可写）：让未配置 Cookie 的普通用户也能解析/下载
    bili_cookie_shared: str | None = None
    quark_cookie_shared: str | None = None
    douyin_cookie_shared: str | None = None
    wechat_cookie_shared: str | None = None
    share_platform_cookies: bool | None = None  # 总开关
    share_cookie_kinds: dict[str, bool] | None = None  # 单平台共享开关：{"bili": bool, ...}
    clear_cookie_shared: list[str] | None = None  # 清除平台共享 Cookie 的平台列表
    # 仅超管：把当前超管自己的个人 Cookie 复制为平台共享 Cookie（服务端解密-再加密，明文不出服务端）
    # True=四个平台；也可传平台列表如 ["bili","wechat"]
    mirror_admin_cookie_to_shared: list[str] | bool | None = None


class TaskActionReq(BaseModel):
    action: str  # pause / resume / cancel / retry


class MarkReadReq(BaseModel):
    ids: list[int] = []


class ProfileReq(BaseModel):
    nickname: str | None = None
