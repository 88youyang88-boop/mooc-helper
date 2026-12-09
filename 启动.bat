@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 挂课宝
color 0F

echo ==========================================
echo   挂课宝 正在启动...
echo ==========================================
echo.

set "PY="
py -3 -c "import sys" >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if not defined PY (
  python -c "import sys" >nul 2>nul
  if not errorlevel 1 set "PY=python"
)
if not defined PY (
  echo [X] 没找到 Python。
  echo     请先安装 Python 3.10 或更高版本，安装时勾选 "Add Python to PATH"。
  echo.
  pause
  exit /b 1
)
echo [1/3] Python 就绪

%PY% -c "import playwright, yaml, webview" >nul 2>nul
if errorlevel 1 (
  echo [2/3] 首次运行，正在安装依赖，大约 1-3 分钟，别关窗口...
  %PY% -m pip install -r requirements.txt
  %PY% -m playwright install chromium
) else (
  echo [2/3] 依赖已就绪
)

echo [3/3] 打开挂课宝窗口
echo.
%PY% desktop.py

echo.
echo 已退出。如果上面有红色报错，把窗口内容截图发出来。
pause
