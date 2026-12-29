# LinkHub 数据库模型（SQLAlchemy 2.0 风格）
from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker
DB_PATH = None  # 由 config 注入


class Base(DeclarativeBase):
    pass


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def gen_uid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


# ---------- 用户 / 角色 ----------
class Role(Base):
    __tablename__ = "roles"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)  # super_admin / user
    name: Mapped[str] = mapped_column(String(64))
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    nickname: Mapped[str | None] = mapped_column(String(64), nullable=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    role: Mapped[Role] = relationship("Role", lazy="joined")


# ---------- 会话（登录态） ----------
class Session(Base):
    __tablename__ = "sessions"
    token: Mapped[str] = mapped_column(String(64), primary_key=True)  # 随机 token（服务端会话）
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    user: Mapped[User] = relationship("User", lazy="joined")


# ---------- 下载任务 ----------
TASK_STATUSES = [
    "pending_parse",   # 待解析
    "parsing",         # 解析中
    "awaiting_confirm",# 待确认
    "queued",          # 排队
    "downloading",     # 下载中
    "paused",          # 已暂停
    "completed",       # 已完成
    "failed",          # 失败
    "cancelled",       # 已取消
]
# 合法状态流转表（严格状态机）
ALLOWED_TRANSITIONS: dict[str, list[str]] = {
    "pending_parse": ["parsing", "awaiting_confirm", "failed", "cancelled"],
    "parsing": ["awaiting_confirm", "failed", "cancelled"],
    "awaiting_confirm": ["queued", "cancelled"],
    "queued": ["downloading", "paused", "cancelled"],
    "downloading": ["paused", "completed", "failed", "cancelled"],
    "paused": ["queued", "cancelled"],
    "failed": ["queued", "cancelled"],  # 失败可重试 -> queued
    "completed": [],
    "cancelled": [],
}


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[str] = mapped_column(String(24), primary_key=True, default=lambda: gen_uid("T"))
    task_no: Mapped[str] = mapped_column(String(24), unique=True, index=True, default=lambda: gen_uid("TN"))  # 任务号
    source_type: Mapped[str] = mapped_column(String(16))  # bilibili / quark / bt
    source_url: Mapped[str] = mapped_column(Text)  # 原始链接
    title: Mapped[str | None] = mapped_column(Text, nullable=True)  # 名称/标题
    file_name: Mapped[str | None] = mapped_column(String(512), nullable=True)  # 文件名
    total_size: Mapped[float] = mapped_column(Float, default=0)  # 总大小（字节）
    downloaded_size: Mapped[float] = mapped_column(Float, default=0)
    progress: Mapped[float] = mapped_column(Float, default=0)  # 0-100
    speed: Mapped[float] = mapped_column(Float, default=0)  # B/s
    status: Mapped[str] = mapped_column(String(32), index=True, default="pending_parse")
    options: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # 清晰度/仅音频/选中文件等
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    creator: Mapped[User] = relationship("User", lazy="joined")
    # 调度用：当前执行句柄信息（不持久化具体进程对象）
    download_dir: Mapped[str | None] = mapped_column(String(512), nullable=True)


class TaskFile(Base):
    """任务内的每个文件进度（B站单文件 / 夸克多文件 / BT 多文件）。"""

    __tablename__ = "task_files"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), index=True)
    idx: Mapped[int] = mapped_column(Integer, default=0)  # 文件序号（aria2 为 file index）
    name: Mapped[str] = mapped_column(String(512), default="")
    size: Mapped[float] = mapped_column(Float, default=0)  # 总大小（字节，未知为 0）
    completed: Mapped[float] = mapped_column(Float, default=0)  # 已完成（字节）
    selected: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending / downloading / completed / skipped
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ParseRecord(Base):
    __tablename__ = "parse_records"
    id: Mapped[str] = mapped_column(String(24), primary_key=True, default=lambda: gen_uid("P"))
    source_type: Mapped[str] = mapped_column(String(16), index=True)
    raw_input: Mapped[str] = mapped_column(Text)  # 原始粘贴文本（截断存储）
    links_found: Mapped[int] = mapped_column(Integer, default=0)
    links_valid: Mapped[int] = mapped_column(Integer, default=0)
    links_unknown: Mapped[int] = mapped_column(Integer, default=0)
    result: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON 摘要
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    creator: Mapped[User] = relationship("User", lazy="joined")


# ---------- 文件库 ----------
class FileItem(Base):
    __tablename__ = "files"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(512))
    size: Mapped[float] = mapped_column(Float, default=0)
    rel_path: Mapped[str] = mapped_column(String(512), unique=True)  # 相对下载根目录路径
    source_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    creator: Mapped[User] = relationship("User", lazy="joined")


# ---------- 操作日志（只增不删） ----------
class OpLog(Base):
    __tablename__ = "op_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    time: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    username: Mapped[str] = mapped_column(String(64), default="system")
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    module: Mapped[str] = mapped_column(String(32), index=True)  # auth/task/parse/user/settings/export/role
    action: Mapped[str] = mapped_column(String(64))
    object: Mapped[str | None] = mapped_column(String(255), nullable=True)
    result: Mapped[str] = mapped_column(String(16), default="success")  # success / failure
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)  # 变更摘要（脱敏）

    user: Mapped[User] = relationship("User", lazy="joined")


# ---------- 登录日志（只增不删） ----------
class LoginLog(Base):
    __tablename__ = "login_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    time: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    username: Mapped[str] = mapped_column(String(64), index=True)
    success: Mapped[bool] = mapped_column(Boolean, index=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    message: Mapped[str | None] = mapped_column(String(255), nullable=True)


# ---------- 站内通知 ----------
class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    level: Mapped[str] = mapped_column(String(16), default="info")  # info/warning/error/success
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---------- 系统设置（KV） ----------
class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)  # JSON


# ---------- 短时下载票据（用于浏览器原生下载，支持超时与大文件） ----------
class DownloadTicket(Base):
    __tablename__ = "download_tickets"
    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    file_id: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
