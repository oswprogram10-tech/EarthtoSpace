@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "GFX_ASSETS=%CD%\gfx_assets"
if not exist ".venv-gfx\ready10.txt" (
  call install_gfx.bat /quiet || goto fail
)
".venv-gfx\Scripts\python.exe" -m gfx_lab.viewer %* || goto fail
exit /b 0
:fail
echo Could not launch. See details above.
pause
exit /b 1
