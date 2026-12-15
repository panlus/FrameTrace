@echo off
setlocal
cd /d "%~dp0react-ui"
where node >nul 2>&1
if errorlevel 1 goto missing_node
where npm >nul 2>&1
if errorlevel 1 goto missing_node
echo FrameTrace React setup - run on an ONLINE Windows computer.
echo Dependencies install only in react-ui. Existing Python app and data remain in place.
set "npm_config_cache=%CD%\.npm-cache"
set "npm_config_userconfig=%CD%\npm-empty.config"
set "npm_config_globalconfig=%CD%\npm-global-empty.config"
set "npm_config_audit=false"
set "npm_config_fund=false"
set "npm_config_update_notifier=false"
set "npm_config_offline=false"
call npm.cmd install --no-audit --no-fund
if errorlevel 1 goto failed
call npm.cmd run build
if errorlevel 1 goto failed
echo.
echo React build and integrity verification succeeded.
echo Close any running FrameTrace server, then run start-frametrace.cmd.
echo Use start-frametrace.cmd --ui legacy to choose the preserved v0.6 frontend.
pause
exit /b 0
:missing_node
echo Node.js 20.19+ or 22.12+ and npm are required. Install them yourself on the online PC.
pause
exit /b 1
:failed
echo.
echo Setup or build failed. React was NOT newly activated.
echo The server uses legacy when no valid verified React build exists.
echo Review the error above. No production database or settings were changed by this script.
pause
exit /b 1
