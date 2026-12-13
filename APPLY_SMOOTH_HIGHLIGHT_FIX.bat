@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "APPLY_SMOOTH_HIGHLIGHT_FIX.py"
) else (
  py -3 "APPLY_SMOOTH_HIGHLIGHT_FIX.py"
)
echo.
pause
