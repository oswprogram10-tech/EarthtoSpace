@echo off
setlocal
cd /d "%~dp0"
call run_gfx.bat --responsive
exit /b %ERRORLEVEL%
