@echo off
setlocal
cd /d "%~dp0"
set "PY=.venv-gfx\Scripts\python.exe"
if not exist "%PY%" goto fail
set "OUT=gfx_results_%RANDOM%"
"%PY%" -m gfx_lab.experiment --baseline --out "%OUT%\before" || goto fail
"%PY%" -m gfx_lab.experiment --out "%OUT%\after" || goto fail
"%PY%" -m gfx_lab.widget_check --out "%OUT%\widget" || goto fail
echo See %OUT% and check the renderer in environment.json
pause
exit /b 0
:fail
echo Check install_gfx.bat, asset extraction and OpenGL 3.3 support.
pause
exit /b 1
