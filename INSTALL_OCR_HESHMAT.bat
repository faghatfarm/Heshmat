@echo off
setlocal enableextensions
cd /d "%~dp0"
echo ============================================================
echo  Heshmat OCR setup: Tesseract language models and PaddleOCR
echo ============================================================
echo This changes only Heshmat's own folders and Heshmat's own Python
echo environment. Heshbil and its Python environment are not modified.
echo.
if not exist ".venv\Scripts\python.exe" (
  echo Run SETUP_HESHMAT.bat first.
  pause
  exit /b 1
)

set "TESSDATA=%USERPROFILE%\.heshmat\ocr\tessdata"
if defined HESHMAT_DATA_DIR set "TESSDATA=%HESHMAT_DATA_DIR%\ocr\tessdata"
if not exist "%TESSDATA%" mkdir "%TESSDATA%"

echo [1/3] Tesseract language models (English and Persian)
echo       Folder: %TESSDATA%
for %%L in (eng fas) do call :getmodel %%L
echo.

echo [2/3] Tesseract program
set "TESS="
if exist "%ProgramFiles%\Tesseract-OCR\tesseract.exe" set "TESS=%ProgramFiles%\Tesseract-OCR\tesseract.exe"
if exist "%ProgramFiles(x86)%\Tesseract-OCR\tesseract.exe" set "TESS=%ProgramFiles(x86)%\Tesseract-OCR\tesseract.exe"
if exist "%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe" set "TESS=%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"
if defined TESS (
  echo       Found: %TESS%
) else (
  where tesseract >nul 2>nul
  if not errorlevel 1 (
    echo       Found on PATH.
  ) else (
    echo       Tesseract was not found. Install it from
    echo       https://github.com/UB-Mannheim/tesseract/wiki
    echo       or use  winget install -e --id UB-Mannheim.TesseractOCR
    echo       You can also point Heshmat to tesseract.exe in Text and OCR, Engines, Choose.
  )
)
echo.

echo [3/3] PaddleOCR (optional: more accurate on difficult scans, about 1 GB to install)
choice /c YN /m "Install PaddleOCR into Heshmat's own environment now"
if errorlevel 2 goto done
".venv\Scripts\python.exe" -m pip install "paddlepaddle>=3.0,<4" "paddleocr>=3.0,<4"
if errorlevel 1 goto failed
echo PaddleOCR installed. Its models download the first time PaddleOCR is used.

:done
echo.
echo OCR setup finished. Start Heshmat and open Text and OCR to check the engines.
pause
exit /b 0

:failed
echo.
echo PaddleOCR could not be installed. Tesseract OCR is not affected.
pause
exit /b 1

:getmodel
set "LNG=%~1"
if exist "%TESSDATA%\%LNG%.traineddata" (
  echo       %LNG%: already installed
  goto :eof
)
if exist "%USERPROFILE%\.heshbil_reader\ocr\tessdata\%LNG%.traineddata" (
  copy /y "%USERPROFILE%\.heshbil_reader\ocr\tessdata\%LNG%.traineddata" "%TESSDATA%\" >nul
  echo       %LNG%: copied from Heshbil's models ^(Heshbil's copy is untouched^)
  goto :eof
)
echo       %LNG%: downloading ...
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/tesseract-ocr/tessdata_fast/raw/main/%LNG%.traineddata' -OutFile '%TESSDATA%\%LNG%.traineddata' } catch { exit 1 }"
if errorlevel 1 (
  echo       %LNG%: download failed. Check your internet connection and run this again.
) else (
  echo       %LNG%: installed
)
goto :eof
