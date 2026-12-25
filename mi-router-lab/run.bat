@echo off
REM 小米路由管家 - Windows 启动脚本
setlocal

cd /d "%~dp0"

if "%MI_HOST%"=="" set MI_HOST=192.168.31.1
if "%MI_PORT%"=="" set MI_PORT=8900

echo ============================================================
echo  小米路由管家
echo  目标路由: %MI_HOST%
echo  面板地址: http://127.0.0.1:%MI_PORT%/
echo ============================================================
echo.

python panel.py %MI_HOST% %MI_PORT%

if errorlevel 1 (
  echo.
  echo 启动失败。确认已安装 Python 3.7+ 并加入 PATH。
  pause
)
endlocal
