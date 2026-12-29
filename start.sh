#!/usr/bin/env bash
# LinkHub 一键启动脚本（Linux / macOS / Git Bash）
set -e
cd "$(dirname "$0")"

PY=".venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "[1/4] 创建虚拟环境 .venv ..."
  python3 -m venv .venv
fi

echo "[2/4] 检查后端依赖 ..."
if ! "$PY" -c "import fastapi, uvicorn, sqlalchemy, passlib, cryptography, httpx, openpyxl, yt_dlp" >/dev/null 2>&1; then
  "$PY" -m pip install -r backend/requirements.txt -q
fi

echo "[3/4] 检查前端构建产物 ..."
if [ ! -f "frontend/dist/index.html" ]; then
  (cd frontend && ( [ -d node_modules ] || npm install --no-audit --no-fund ) && npm run build)
fi

echo "[4/4] 启动 LinkHub 服务（127.0.0.1:8000）..."
echo "      启动后请访问: http://127.0.0.1:8000   （按 Ctrl+C 停止服务）"
exec "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --app-dir backend
