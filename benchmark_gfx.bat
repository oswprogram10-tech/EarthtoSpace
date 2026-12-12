@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not exist ".venv-gfx\ready10.txt" (
  call install_gfx.bat /quiet || goto fail
)
".venv-gfx\Scripts\python.exe" -m gfx_lab.winbench %* || goto fail
echo Complete. Check result.json for hardware and latency status. No files were sent.
pause
exit /b 0
:fail
echo Benchmark failed. Check the logs, Python 3.12 x64, assets and OpenGL 3.3 support.
pause
exit /b 1
