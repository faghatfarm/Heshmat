@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
set "PROJECT_ROOT=%SCRIPT_DIR%"
if not exist "%PROJECT_ROOT%narrator_service.py" if exist "%SCRIPT_DIR%..\narrator_service.py" set "PROJECT_ROOT=%SCRIPT_DIR%..\"
if exist "%PROJECT_ROOT%.venv\Scripts\python.exe" (
  "%PROJECT_ROOT%.venv\Scripts\python.exe" "%SCRIPT_DIR%apply_smart_pause_fix.py"
) else (
  py -3 "%SCRIPT_DIR%apply_smart_pause_fix.py"
)
if errorlevel 1 (
  echo.
  echo Installation failed. No source was changed unless SUCCESS was displayed.
  pause
  exit /b 1
)
echo.
echo Restart Heshmat to use the fix.
pause
