@echo off
setlocal
cd /d "%~dp0"
set "FT_PY=python"
if exist "%~dp0runtime\python\python.exe" (
    set "FT_PY=%~dp0runtime\python\python.exe"
    set "PYTHONNOUSERSITE=1"
) else (
    python --version >nul 2>&1
    if errorlevel 1 (
        echo Python was not found. Install Python 3.12+ or run FrameTrace.exe with bundled runtime.
        pause
        exit /b 1
    )
)
echo Starting FrameTrace (debug console mode). Keep this window open. Press Ctrl+C to stop.
"%FT_PY%" -B server.py --cobalt --douyin-api --open %*
set "FRAMETRACE_EXIT=%ERRORLEVEL%"
if not "%FRAMETRACE_EXIT%"=="0" (
    echo FrameTrace stopped with exit code %FRAMETRACE_EXIT%.
    pause
)
exit /b %FRAMETRACE_EXIT%
