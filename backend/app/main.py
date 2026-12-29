# 路由汇总 + FastAPI 应用入口
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import BASE_DIR, DOWNLOAD_DIR
from .db import init_db
from .middleware import NoStoreApiMiddleware
from .routers import auth, dashboard, export, files, logs, parse, settings, tasks, users
from .scheduler import start_scheduler

app = FastAPI(title="LinkHub · 链接解析与下载任务管理系统", version="1.0.0")

app.add_middleware(NoStoreApiMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(parse.router)
app.include_router(tasks.router)
app.include_router(files.router)
app.include_router(logs.router)
app.include_router(settings.router)
app.include_router(dashboard.router)
app.include_router(export.router)


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=400, content={"code": 2, "msg": "参数校验失败", "data": exc.errors()[:3]})


@app.exception_handler(StarletteHTTPException)
async def http_exc_handler(request: Request, exc: StarletteHTTPException):
    msg = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
    return JSONResponse(status_code=exc.status_code, content={"code": exc.status_code, "msg": msg, "data": None})


@app.exception_handler(Exception)
async def global_handler(request: Request, exc: Exception):
    import traceback

    traceback.print_exc()
    return JSONResponse(status_code=500, content={"code": 500, "msg": f"服务器内部错误：{str(exc)[:200]}", "data": None})


@app.on_event("startup")
def on_startup():
    init_db()
    # 云端/容器（Linux）没有 Windows 版 bin/aria2c.exe：启动时自举 aria2c（apt 或 Debian 镜像解包），
    # 失败只记录日志不阻塞启动；BT 功能届时会如实提示缺少 aria2。
    try:
        from .aria2_bootstrap import apply_linux_bootstrap

        p = apply_linux_bootstrap(log_fn=lambda m: print(f"[aria2-bootstrap] {m}", flush=True))
        if os.name != "nt":
            print(f"[aria2-bootstrap] 最终 aria2c = {p or '未找到（BT 在云端不可用）'}", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"[aria2-bootstrap] 自举失败（不影响启动）: {e}", flush=True)
    start_scheduler()


@app.get("/api/health")
def health():
    return {"code": 0, "msg": "ok", "data": {"service": "linkhub"}}


# 前端静态资源（生产模式：vite build 产物；云沙箱发布时使用 web/ 目录）
_DIST_CANDIDATES = [BASE_DIR / "frontend" / "dist", BASE_DIR / "web"]
DIST = next((p for p in _DIST_CANDIDATES if (p / "index.html").is_file()), _DIST_CANDIDATES[0])
_HTML_NO_STORE = "no-store, no-cache, must-revalidate, private, max-age=0"


def _no_cache_html(resp: FileResponse) -> FileResponse:
    """HTML 入口禁止浏览器/边缘缓存：index.html 引用带哈希的 chunk，旧 index.html 会继续加载旧前端。"""
    resp.headers["Cache-Control"] = _HTML_NO_STORE
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp


if (DIST / "index.html").is_file():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{full_path:path}")
    def spa(full_path: str):
        # API 404 与静态资源兜底
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"code": 404, "msg": "接口不存在", "data": None})
        f = DIST / full_path
        if full_path and f.is_file():
            resp = FileResponse(f)
            if (f.suffix or "").lower() in (".html", ".htm"):
                return _no_cache_html(resp)
            return resp
        return _no_cache_html(FileResponse(DIST / "index.html"))
