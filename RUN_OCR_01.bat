@echo off
setlocal EnableExtensions DisableDelayedExpansion
title Heshmat - OCR-03 Diagnostics
pushd "%~dp0" || exit /b 2
echo Heshmat OCR-03  -  local benchmark and regression checks
echo This may take several minutes. Only installed OCR models will be used.
echo.
if not exist "ocr01\run.py" goto missing
if not exist "ocr01\fixtures.py" goto partial
if not exist "ocr01\probe.py" goto partial
if not exist "ocr01\startup.py" goto partial
if not exist "ocr01\test_ocr03.py" goto partial
if not exist "ocr01\resources.py" goto partial
if not exist "ocr01\persistence.py" goto missing
if not exist "paddle_worker.py" goto missing
if not exist "ocr_service.py" goto missing
if not exist "main.py" goto missing
set "HSM_PY="
set "HSM_FLAG="
if exist ".venv\Scripts\python.exe" call :probe ".venv\Scripts\python.exe"
if exist "venv\Scripts\python.exe" call :probe "venv\Scripts\python.exe"
if exist "env\Scripts\python.exe" call :probe "env\Scripts\python.exe"
if exist "python\python.exe" call :probe "python\python.exe"
if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\python.exe" call :probe "%VIRTUAL_ENV%\Scripts\python.exe"
if not defined HSM_PY if exist "%LocalAppData%\Programs\Python\Python312\python.exe" call :probe "%LocalAppData%\Programs\Python\Python312\python.exe"
if not defined HSM_PY call :probe "py.exe" -3.12
if not defined HSM_PY call :probe "py.exe" -3
if not defined HSM_PY call :probe "python.exe"
if not defined HSM_PY goto nopython
echo Using %HSM_FLAG% "%HSM_PY%"
"%HSM_PY%" %HSM_FLAG% -B -u -X utf8 "ocr01\run.py" --open
set "HSM_RESULT=%ERRORLEVEL%"
echo.
if "%HSM_RESULT%"=="0" echo All executed checks passed.
if "%HSM_RESULT%"=="1" echo Finished. Some quality checks failed. Please send the report as it is.
if "%HSM_RESULT%"=="2" echo Incomplete run. See the report or the message above.
if "%HSM_RESULT%"=="3" echo Finished with skipped checks. See the report.
goto done

:probe
if defined HSM_PY exit /b 0
"%~1" %~2 -B -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3,10) else 1)" >nul 2>nul
if errorlevel 1 exit /b 0
set "HSM_PY=%~1"
set "HSM_FLAG=%~2"
exit /b 0

:partial
echo This update needs your original OCR-01 test folder.
echo Keep the existing ocr01 folder and merge the updated files into it.
set "HSM_RESULT=2"
goto done

:missing
echo The extracted files are not beside Heshmat main.py.
echo Copy the contents of Heshmat_OCR_03 into the folder containing main.py.
set "HSM_RESULT=2"
goto done

:nopython
echo No working Heshmat Python 3.10+ runtime was found. Python 3.12 is recommended.
echo OCR-01 needs an existing Heshmat Python runtime.
set "HSM_RESULT=2"

:done
popd
echo.
pause
exit /b %HSM_RESULT%
