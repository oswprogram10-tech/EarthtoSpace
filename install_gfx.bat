@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=.venv-gfx\Scripts\python.exe"
if not exist "%PY%" py -3.12 -m venv .venv-gfx
if not exist "%PY%" goto fail
"%PY%" -c "import sys; assert sys.version_info[:2]==(3,12) and sys.maxsize>2**32" || goto fail
"%PY%" -m pip install -r gfx_lab\requirements.txt || goto fail
if exist "game\core\engine.py" (
  "%PY%" -m pip install numba msgpack zstandard || goto fail
)
"%PY%" -m gfx_lab.winbench --verify || goto fail
"%PY%" -m gfx_lab.prime gfx_assets || goto fail
echo ready>".venv-gfx\ready10.txt"
echo Ready. Open run_gfx.bat or benchmark_gfx.bat
if /i not "%~1"=="/quiet" pause
exit /b 0
:fail
echo Check Python 3.12 x64, py launcher, package extraction, and network.
if /i not "%~1"=="/quiet" pause
exit /b 1
