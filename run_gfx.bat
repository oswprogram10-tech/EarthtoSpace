@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv-gfx\Scripts\python.exe" (
  echo Run install_gfx.bat first.
  pause
  exit /b 1
)
".venv-gfx\Scripts\python.exe" -m gfx_lab.viewer %*
if errorlevel 1 pause
