@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "APPLY_TEXT_LINE_GEOMETRY_FIX.py"
) else (
  py -3 "APPLY_TEXT_LINE_GEOMETRY_FIX.py"
)
echo.
pause
