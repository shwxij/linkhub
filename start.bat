@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"
echo ============================================================
echo   LinkHub · 链接解析与下载任务管理系统  一键启动
echo ============================================================

set "PY=.venv\Scripts\python.exe"
set "NEED_PIP=0"

if not exist "%PY%" (
  echo [1/5] 未检测到虚拟环境，正在创建 .venv ...
  where py >nul 2>nul
  if !errorlevel! equ 0 (
    py -3 -m venv .venv
  ) else (
    python -m venv .venv
  )
  if errorlevel 1 (
    echo [错误] 创建虚拟环境失败，请先安装 Python 3.11+ 并加入 PATH
    pause
    exit /b 1
  )
  set "NEED_PIP=1"
) else (
  echo [1/5] 已检测到虚拟环境 .venv
)

echo [2/5] 检查并安装后端依赖 ...
"%PY%" -c "import fastapi, uvicorn, sqlalchemy, passlib, cryptography, httpx, openpyxl, yt_dlp" >nul 2>nul
if errorlevel 1 (
  "%PY%" -m pip install -r backend\requirements.txt -q
  if errorlevel 1 (
    echo [错误] 后端依赖安装失败，请检查网络或 pip 源
    pause
    exit /b 1
  )
) else (
  echo       后端依赖已就绪
)

echo [3/5] 检查前端构建产物 ...
if not exist "frontend\dist\index.html" (
  where npm >nul 2>nul
  if errorlevel 1 (
    echo [错误] 未找到 frontend\dist 且系统未安装 Node.js/npm，无法构建前端
    echo        请安装 Node.js 18+ 后重新运行本脚本
    pause
    exit /b 1
  )
  pushd frontend
  if not exist node_modules (
    call npm install --no-audit --no-fund
  )
  call npm run build
  popd
  if not exist "frontend\dist\index.html" (
    echo [错误] 前端构建失败
    pause
    exit /b 1
  )
) else (
  echo       前端构建产物已就绪
)

echo [4/5] 检查外部依赖（yt-dlp / aria2 / ffmpeg）...
where yt-dlp >nul 2>nul
if errorlevel 1 (
  if not exist ".venv\Scripts\yt-dlp.exe" (
    echo       未检测到 yt-dlp，正在安装 ...
    "%PY%" -m pip install yt-dlp -q
  )
)
if not exist "bin\aria2c.exe" (
  where aria2c >nul 2>nul
  if errorlevel 1 echo       [提示] 未找到 aria2c.exe，BT 下载不可用。请将 aria2c.exe 放入 bin\ 目录（详见 README）
)
if not exist "bin\ffmpeg.exe" (
  where ffmpeg >nul 2>nul
  if errorlevel 1 echo       [提示] 未找到 ffmpeg，B站高清合并与音频转码受限，建议将 ffmpeg.exe 放入 bin\ 目录
)

echo [5/5] 启动 LinkHub 服务（仅监听本机 127.0.0.1:8000）...
echo       启动后请访问: http://127.0.0.1:8000   （按 Ctrl+C 停止服务）
rem 延迟 3 秒后再打开浏览器，避免服务尚未就绪时出现“无法访问”
start "" /min cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:8000"
"%PY%" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --app-dir backend
endlocal
