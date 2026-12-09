@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Heshmat environment not found.
  echo Run SETUP_HESHMAT.bat first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" main.py
if errorlevel 1 (
  echo.
  echo Heshmat closed with an error. See the message above.
  pause
)
