@echo off
setlocal
cd /d "%~dp0"
echo FrameTrace yt-dlp setup - run this only on your ONLINE Windows computer.
echo This downloads the official yt-dlp.exe into this project's tools folder.
echo No global install, system PATH change, ffmpeg, cookies or video downloads.
set "FT_PY=python"
if exist "%~dp0runtime\python\python.exe" (
    set "FT_PY=%~dp0runtime\python\python.exe"
    set "PYTHONNOUSERSITE=1"
) else (
    where python >nul 2>&1
    if errorlevel 1 goto missing_python
)
"%FT_PY%" -B "%~dp0scripts\setup_ytdlp.py"
if errorlevel 1 goto failed
echo.
echo Setup completed. Restart FrameTrace via FrameTrace.exe or start-frametrace.cmd.
pause
exit /b 0
:missing_python
echo Python 3 is required. Use the Python that already starts FrameTrace.
goto manual
:failed
echo.
echo Setup failed. The previous tool was retained. Review the error above.
:manual
echo Manual: download yt-dlp.exe from https://github.com/yt-dlp/yt-dlp/releases
echo Verify official SHA2-256SUMS and place it in this project's tools folder.
pause
exit /b 1
