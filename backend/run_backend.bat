@echo off
chcp 65001 >nul
title UAA Backend
cd /d "%~dp0"
echo ============================================
echo  Universal AI Answer - 本机 AI 后端
echo ============================================
echo.
echo 检查依赖...
python -c "import fastapi, uvicorn, httpx" >nul 2>&1
if errorlevel 1 (
  echo 首次运行，正在安装依赖（只需一次）...
  python -m pip install -r requirements.txt
)
echo.
echo 检查本地 Ollama...
curl -s --noproxy * --max-time 3 http://127.0.0.1:11434/api/tags >nul 2>&1
if errorlevel 1 (
  echo [提示] 未检测到 Ollama。若使用「本地免费模型」，请先安装并启动 Ollama；
  echo        或在设置中心选择「自带 API Key」。
) else (
  echo [OK] 本地 Ollama 已运行。
)
echo.
echo 启动服务： http://127.0.0.1:8000   （按 Ctrl+C 停止）
echo 本地网页版：用浏览器打开 ..\web\index.html
echo.
python -m uvicorn main:app --host 127.0.0.1 --port 8000
pause
