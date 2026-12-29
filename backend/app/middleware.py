# 缓存隔离中间件：登录态 user-scoped 的 GET 响应一律禁止任何中间层/浏览器缓存。
#
# 背景：线上经云网关（边缘节点 eo-cache-status）转发，若响应缺少 Cache-Control，
# GET 接口的 JSON 可能被边缘缓存按 URL 复用（不区分 X-Auth-Token），
# 导致「管理员登录后查看的最近解析/任务/日志」被随后访问同一 URL 的其他普通用户读到。
# 这里对全部 /api/* 响应统一加上 no-store（SSE 已自带 no-cache，也会被覆盖为等价更强语义）。
from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware

_NO_STORE = "no-store, no-cache, must-revalidate, private, max-age=0"


class NoStoreApiMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        path = request.url.path or ""
        if path.startswith("/api/"):
            response.headers["Cache-Control"] = _NO_STORE
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
            # 让 CDN 不把带鉴权头的响应按公共资源缓存
            vary = response.headers.get("Vary") or ""
            parts = [p.strip() for p in vary.split(",") if p.strip()]
            for k in ("X-Auth-Token", "Authorization", "Cookie"):
                if k not in parts:
                    parts.append(k)
            if parts:
                response.headers["Vary"] = ", ".join(parts)
        return response
