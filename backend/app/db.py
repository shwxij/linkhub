# 数据库初始化 + 种子数据
from __future__ import annotations

import datetime as dt
import os
import secrets

from sqlalchemy import select, text

from .config import ENGINE, SessionLocal
from .models import (
    ALLOWED_TRANSITIONS,
    Base,
    FileItem,
    LoginLog,
    Notification,
    OpLog,
    ParseRecord,
    Role,
    Session,
    Task,
    User,
)
from .security import hash_password

# 初始管理员密码：云环境可用 LINKHUB_ADMIN_PASSWORD 覆盖（不落盘）；
# 未设置时沿用本机交付默认密码；若开启 LINKHUB_RANDOM_ADMIN_PASSWORD=1 则生成随机密码并打印到启动日志。
SUPER_ADMIN = "admin007"
_DEFAULT_ADMIN_PWD = "Wn3%Yb6^Th1*Jf5(Qs0)"


def _resolve_admin_password() -> str:
    env_pwd = (os.environ.get("LINKHUB_ADMIN_PASSWORD") or "").strip()
    if env_pwd:
        return env_pwd
    if os.environ.get("LINKHUB_RANDOM_ADMIN_PASSWORD") == "1":
        return "Lh-" + secrets.token_urlsafe(12)
    return _DEFAULT_ADMIN_PWD


def _seed_super_admin(db, role) -> None:
    if db.scalar(select(User).where(User.username == SUPER_ADMIN)) is not None:
        return
    pwd = _resolve_admin_password()
    db.add(
        User(
            username=SUPER_ADMIN,
            password_hash=hash_password(pwd),
            nickname="超级管理员",
            role_id=role.id,
        )
    )
    print(f"[linkhub] 已创建初始超级管理员 {SUPER_ADMIN}，初始密码：{pwd}（请登录后在个人中心修改）", flush=True)


def init_db() -> None:
    Base.metadata.create_all(ENGINE)
    with SessionLocal() as db:
        # 角色
        if db.scalar(select(Role).where(Role.code == "super_admin")) is None:
            db.add(Role(code="super_admin", name="超级管理员", description="拥有全部权限"))
        if db.scalar(select(Role).where(Role.code == "user")) is None:
            db.add(Role(code="user", name="普通用户", description="可管理自己的任务和文件"))
        db.commit()
        # 超级管理员 admin007（密码可由环境变量覆盖；已有账号不受影响）
        role = db.scalar(select(Role).where(Role.code == "super_admin"))
        _seed_super_admin(db, role)
        # 演示普通用户
        role_user = db.scalar(select(Role).where(Role.code == "user"))
        if db.scalar(select(User).where(User.username == "demo")) is None:
            db.add(
                User(
                    username="demo",
                    password_hash=hash_password("Demo@12345"),
                    nickname="演示用户",
                    role_id=role_user.id,
                )
            )
        db.commit()
        _seed_demo(db)


def _seed_demo(db) -> None:
    """示例任务与日志，便于演示（仅首次创建）。"""
    admin = db.scalar(select(User).where(User.username == SUPER_ADMIN))
    demo = db.scalar(select(User).where(User.username == "demo"))
    now = dt.datetime.now(dt.timezone.utc)
    if db.scalar(select(Task).limit(1)) is None:
        tasks = [
            Task(
                id="T-seed-0001", task_no="20261228001", source_type="bilibili",
                source_url="https://www.bilibili.com/video/BV1xxxSEED1",
                title="示例·B站视频解析记录", file_name="示例视频.mp4",
                total_size=1024 * 1024 * 128, downloaded_size=1024 * 1024 * 128,
                progress=100, status="completed", created_by=demo.id,
                created_at=now - dt.timedelta(days=6), finished_at=now - dt.timedelta(days=6),
            ),
            Task(
                id="T-seed-0002", task_no="20261228002", source_type="bt",
                source_url="magnet:?xt=urn:btih:0000000000000000000000000000000000000002",
                title="示例·BT 任务（失败）", total_size=1024 * 1024 * 512, downloaded_size=0,
                progress=0, status="failed", error="示例：磁力元数据获取超时",
                created_by=demo.id, created_at=now - dt.timedelta(days=4),
            ),
            Task(
                id="T-seed-0003", task_no="20261228003", source_type="quark",
                source_url="https://pan.quark.cn/s/seed0003",
                title="示例·夸克分享", file_name="示例文档.pdf",
                total_size=1024 * 1024 * 8, downloaded_size=1024 * 1024 * 8,
                progress=100, status="completed", created_by=admin.id,
                created_at=now - dt.timedelta(days=2), finished_at=now - dt.timedelta(days=2),
            ),
            Task(
                id="T-seed-0004", task_no="20261228004", source_type="bilibili",
                source_url="https://www.bilibili.com/video/BV1xxxSEED4",
                title="示例·已取消任务", total_size=1024 * 1024 * 64, progress=0,
                status="cancelled", created_by=demo.id, created_at=now - dt.timedelta(days=1),
            ),
        ]
        db.add_all(tasks)
        db.add(FileItem(task_id="T-seed-0001", name="示例视频.mp4", size=1024*1024*128, rel_path="bilibili/示例视频.mp4", source_type="bilibili", created_by=demo.id))
        db.add(FileItem(task_id="T-seed-0003", name="示例文档.pdf", size=1024*1024*8, rel_path="quark/示例文档.pdf", source_type="quark", created_by=admin.id))
    if db.scalar(select(OpLog).limit(1)) is None:
        db.add_all([
            OpLog(time=now - dt.timedelta(days=6), user_id=admin.id, username=SUPER_ADMIN, module="auth", action="login", object="-", result="success", detail="种子数据：管理员登录"),
            OpLog(time=now - dt.timedelta(days=5), user_id=demo.id, username="demo", module="parse", action="parse_links", object="bilibili.com", result="success", detail="解析 3 条链接，3 条有效"),
            OpLog(time=now - dt.timedelta(days=4), user_id=demo.id, username="demo", module="task", action="cancel", object="T-seed-0002", result="success", detail="示例取消操作"),
            OpLog(time=now - dt.timedelta(days=3), user_id=admin.id, username=SUPER_ADMIN, module="user", action="create", object="demo", result="success", detail="创建演示用户"),
            OpLog(time=now - dt.timedelta(days=2), user_id=admin.id, username=SUPER_ADMIN, module="settings", action="update", object="max_concurrent", result="success", detail="最大并发数 2 -> 2"),
            OpLog(time=now - dt.timedelta(days=1), user_id=admin.id, username=SUPER_ADMIN, module="export", action="export_tasks", object="tasks.xlsx", result="success", detail="导出 4 条任务记录，筛选：全部"),
        ])
    if db.scalar(select(LoginLog).limit(1)) is None:
        db.add_all([
            LoginLog(time=now - dt.timedelta(days=6), username=SUPER_ADMIN, success=True, ip="127.0.0.1", user_agent="seed", message="登录成功"),
            LoginLog(time=now - dt.timedelta(days=5), username="demo", success=True, ip="127.0.0.1", user_agent="seed", message="登录成功"),
            LoginLog(time=now - dt.timedelta(days=5), username="demo", success=False, ip="127.0.0.1", user_agent="seed", message="密码错误"),
        ])
    if db.scalar(select(Notification).limit(1)) is None:
        db.add_all([
            Notification(user_id=demo.id, title="任务完成", content="示例任务 T-seed-0001 已完成", level="success", is_read=False),
            Notification(user_id=demo.id, title="任务失败", content="示例任务 T-seed-0002 失败：磁力元数据获取超时", level="error", is_read=False),
        ])
    if db.scalar(select(ParseRecord).limit(1)) is None:
        db.add_all([
            ParseRecord(source_type="bilibili", raw_input="https://www.bilibili.com/video/BV1xxxSEED1", links_found=1, links_valid=1, created_by=demo.id, created_at=now - dt.timedelta(days=6)),
            ParseRecord(source_type="quark", raw_input="https://pan.quark.cn/s/seed0003", links_found=1, links_valid=1, created_by=admin.id, created_at=now - dt.timedelta(days=2)),
        ])
    db.commit()


if __name__ == "__main__":
    init_db()
    print("DB initialized at", ENGINE.url)
