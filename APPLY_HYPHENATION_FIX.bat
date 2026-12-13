@echo off
setlocal
cd /d "%~dp0"
if not exist "smart_pause.py" (
  echo ERROR: smart_pause.py was not found.
  echo Put this BAT file and apply_hyphenation_fix.py beside smart_pause.py in the Heshmat project root.
  pause
  exit /b 1
)
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "apply_hyphenation_fix.py"
) else (
  py -3 "apply_hyphenation_fix.py"
)
if errorlevel 1 (
  echo.
  echo Installation failed. No successful update was confirmed.
) else (
  echo.
  echo Installation completed.
)
pause
