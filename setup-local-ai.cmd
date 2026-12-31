@echo off
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
chcp 65001 >nul 2>&1
cd /d "%~dp0"
set "FT_PY=python"
if exist "%~dp0runtime\python\python.exe" (
    set "FT_PY=%~dp0runtime\python\python.exe"
) else (
    where python >nul 2>&1
    if errorlevel 1 (
        echo [FrameTrace] 未找到 Python 运行环境。请重新安装帧迹或安装 Python 3.12 及以上版本。
        echo [FrameTrace] Python runtime not found. Please reinstall FrameTrace or install Python 3.12+.
        pause
        exit /b 1
    )
)
"%FT_PY%" -B "%~dp0scripts\setup_local_ai.py" %*
set "FT_EXIT=%ERRORLEVEL%"
if not "%FT_EXIT%"=="0" (
    echo.
    echo [FrameTrace] EXIT=%FT_EXIT%
    pause
)
exit /b %FT_EXIT%
