@echo off
rem Convenience entry point; the root script performs the single install/build sequence.
call "%~dp0..\setup-react.cmd"
exit /b %ERRORLEVEL%
