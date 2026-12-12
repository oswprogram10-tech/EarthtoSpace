@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv-gfx\Scripts\python.exe" py -3.12 -m venv .venv-gfx
if errorlevel 1 goto fail
".venv-gfx\Scripts\python.exe" -m pip install -r gfx_lab\requirements.txt
if errorlevel 1 goto fail
if exist "game\core\engine.py" (
  ".venv-gfx\Scripts\python.exe" -m pip install numba msgpack zstandard
  if errorlevel 1 goto fail
)
if exist "gfx_assets\catalog.json" (
  ".venv-gfx\Scripts\python.exe" -m gfx_lab.prime gfx_assets
  if errorlevel 1 echo Optional cache preparation failed. Check the assets ZIP.
)
echo Ready. Open run_gfx.bat
pause
exit /b 0
:fail
echo Check Python 3.12 x64, the py launcher and your internet connection.
pause
exit /b 1
