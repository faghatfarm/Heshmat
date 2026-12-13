@echo off
setlocal EnableExtensions DisableDelayedExpansion
title Heshmat Voice Integration Installer
echo.
echo  Heshmat - Voice Integration
echo  One-click installer. No Command Prompt typing is required.
echo.
set "PROJECT_ROOT=%~dp0"
if exist "%PROJECT_ROOT%main.py" goto check_project
set "PROJECT_ROOT="
echo Select your Heshmat project folder in the next window.
for /f "usebackq delims=" %%I in (`powershell -NoProfile -STA -Command "Add-Type -AssemblyName System.Windows.Forms; $d=New-Object System.Windows.Forms.FolderBrowserDialog; $d.Description='Select the Heshmat project folder (the folder containing main.py)'; $d.ShowNewFolderButton=$false; if($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK){[Console]::Write($d.SelectedPath)}"`) do set "PROJECT_ROOT=%%I"
if not defined PROJECT_ROOT goto cancelled
if not "%PROJECT_ROOT:~-1%"=="\" set "PROJECT_ROOT=%PROJECT_ROOT%\"

:check_project
if not exist "%PROJECT_ROOT%main.py" goto bad_project
if not exist "%PROJECT_ROOT%backend.py" goto bad_project
if not exist "%PROJECT_ROOT%narrator_service.py" goto bad_project
if not exist "%PROJECT_ROOT%ui\index.html" goto bad_project
if not exist "%PROJECT_ROOT%ui\narrator.js" goto bad_project
if not exist "%PROJECT_ROOT%ui\styles.css" goto bad_project

set "PYTHON_KIND="
set "PYTHON_EXE="
if exist "%PROJECT_ROOT%.venv\Scripts\python.exe" (
  set "PYTHON_EXE=%PROJECT_ROOT%.venv\Scripts\python.exe"
  set "PYTHON_KIND=VENV"
)
if defined PYTHON_KIND goto python_ready
where py >nul 2>nul
if not errorlevel 1 (
  py -3.12 --version >nul 2>nul
  if not errorlevel 1 set "PYTHON_KIND=PY312"
)
if defined PYTHON_KIND goto python_ready
where python >nul 2>nul
if not errorlevel 1 set "PYTHON_KIND=PY"
if not defined PYTHON_KIND goto no_python

:python_ready
where certutil >nul 2>nul
if errorlevel 1 goto no_certutil
cd /d "%PROJECT_ROOT%"
set "PAYLOAD_DIR=%TEMP%\HeshmatVoicePayload_%RANDOM%_%RANDOM%"
mkdir "%PAYLOAD_DIR%" >nul 2>nul
if not exist "%PAYLOAD_DIR%" goto payload_error
echo Preparing the bundled installation files...
> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZnJvbSBwYXRobGliIGltcG9ydCBQYXRoCmZyb20gZGF0ZXRpbWUgaW1wb3J0IGRhdGV0aW1lCmlt
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cG9ydCBzaHV0aWwsIHB5X2NvbXBpbGUKClJPT1Q9UGF0aChfX2ZpbGVfXykucmVzb2x2ZSgpLnBh
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cmVudApSRVFVSVJFRD0oImJhY2tlbmQucHkiLCJtYWluLnB5IiwibmFycmF0b3Jfc2VydmljZS5w
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo eSIsInVpL2luZGV4Lmh0bWwiLCJ1aS9uYXJyYXRvci5qcyIsInVpL3N0eWxlcy5jc3MiLCJrb2tv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cm9fZW5naW5lLnB5Iiwia29rb3JvX3dvcmtlci5weSIpCgpkZWYgYWJvcnQobWVzc2FnZSk6CiAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICBwcmludCgiRVJST1I6IixtZXNzYWdlKQogICAgcmFpc2UgU3lzdGVtRXhpdCgxKQoKZGVmIHJl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cGxhY2Vfb25lKHNvdXJjZSxvbGQsbmV3LGxhYmVsKToKICAgIG49c291cmNlLmNvdW50KG9sZCkK
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgIGlmIG4hPTE6CiAgICAgICAgYWJvcnQoZiJ7bGFiZWx9OiBleHBlY3RlZCBvbmUgZXhhY3Qg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bWF0Y2gsIGZvdW5kIHtufS4gTm8gc291cmNlIGZpbGVzIGhhdmUgYmVlbiBjaGFuZ2VkLiIpCiAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICByZXR1cm4gc291cmNlLnJlcGxhY2Uob2xkLG5ldywxKQoKZGVmIG1haW4oKToKICAgIG1pc3Np
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bmc9W3ggZm9yIHggaW4gUkVRVUlSRUQgaWYgbm90IChST09UL3gpLmlzX2ZpbGUoKV0KICAgIGlm
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo IG1pc3Npbmc6CiAgICAgICAgYWJvcnQoIlJ1biB0aGlzIHNjcmlwdCBmcm9tIHRoZSBIZXNobWF0
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo IHByb2plY3Qgcm9vdC4gTWlzc2luZzogIisiLCAiLmpvaW4obWlzc2luZykpCiAgICBlZGl0cz17
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo fQoKICAgIHA9Uk9PVC8iYmFja2VuZC5weSI7cz1wLnJlYWRfdGV4dChlbmNvZGluZz0idXRmLTgi
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo KQogICAgZWRpdHNbcF09cmVwbGFjZV9vbmUocywKICAgICAgJ2lmIGtleSBub3QgaW4geyJ0aGVt
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZSIsICJwZGZfdGhlbWVfbW9kZSIsICJuYXJyYXRvcl9oaWdobGlnaHQifTonLAogICAgICAnaWYg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo a2V5IG5vdCBpbiB7InRoZW1lIiwgInBkZl90aGVtZV9tb2RlIiwgIm5hcnJhdG9yX2hpZ2hsaWdo
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dCIsICJ2b2ljZV9rZXkiLCAia29rb3JvX21ldGhvZCIsICJrb2tvcm9fbW9kZWwiLCAia29rb3Jv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo X2NwdV9wb3dlciJ9OicsCiAgICAgICJzZXR0aW5ncyB3aGl0ZWxpc3QiKQoKICAgIHA9Uk9PVC8i
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bWFpbi5weSI7cz1wLnJlYWRfdGV4dChlbmNvZGluZz0idXRmLTgiKQogICAgZWRpdHNbcF09cmVw
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bGFjZV9vbmUocywnICAgICAgICBhcGkubmFycmF0b3Jfc3RvcCgpXG4gICAgICAgIGFwaS5vY3Jf
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo c2h1dGRvd24oKScsCiAgICAgICcgICAgICAgIGFwaS5uYXJyYXRvcl9zdG9wKClcbiAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo YXBpLm5hcnJhdG9yX3NodXRkb3duX3ZvaWNlX2VuZ2luZSgpXG4gICAgICAgIGFwaS5vY3Jfc2h1
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dGRvd24oKScsInNodXRkb3duIikKCiAgICBwPVJPT1QvIm5hcnJhdG9yX3NlcnZpY2UucHkiO3M9
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cC5yZWFkX3RleHQoZW5jb2Rpbmc9InV0Zi04IikKICAgIGlmICJmcm9tIGtva29yb19lbmdpbmUg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aW1wb3J0IEtva29yb0VuZ2luZSIgaW4gczoKICAgICAgICBhYm9ydCgiVm9pY2UgaW50ZWdyYXRp
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo b24gYWxyZWFkeSBhcHBlYXJzIHRvIGJlIGluc3RhbGxlZC4iKQogICAgcz1yZXBsYWNlX29uZShz
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo LAogICAgICAnZnJvbSBwZGZfdGV4dCBpbXBvcnQgZXh0cmFjdF9uYXRpdmVfcGFnZV90ZXh0XG5c
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo blZPSUNFUyA9IHsiZW4iOiAiZW4tVVMtR3V5TmV1cmFsIiwgImZhIjogImZhLUlSLUZhcmlkTmV1
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cmFsIn0nLAogICAgICAnZnJvbSBwZGZfdGV4dCBpbXBvcnQgZXh0cmFjdF9uYXRpdmVfcGFnZV90
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZXh0XG5mcm9tIGtva29yb19lbmdpbmUgaW1wb3J0IEtva29yb0VuZ2luZSwgVk9JQ0VfQ0hPSUNF
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo UywgVk9JQ0VfQllfS0VZLCBDUFVfUFJPRklMRVMsIERFRkFVTFRfQ1BVX1BST0ZJTEVcblxuVk9J
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Q0VTID0geyJlbiI6ICJlbi1VUy1HdXlOZXVyYWwiLCAiZmEiOiAiZmEtSVItRmFyaWROZXVyYWwi
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo fScsCiAgICAgICJuYXJyYXRvciBpbXBvcnRzIikKICAgIHM9cmVwbGFjZV9vbmUocywKICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo JyAgICAgICAgc2VsZi5iYWNrZW5kLCBzZWxmLnN5bnRoLCBzZWxmLnBsYXllcl9mYWN0b3J5ID0g
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo YmFja2VuZCwgc3ludGgsIHBsYXllcl9mYWN0b3J5XG4gICAgICAgICMgb2NyOiBPY3JTZXJ2aWNl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo IChPQ1IgdGV4dCArIG9uZS1wYWdlLWFoZWFkIGJhY2tncm91bmQgT0NSKTsgc21hcnQ6IFNtYXJ0
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo UGF1c2VTdG9yZS4nLAogICAgICAnJycgICAgICAgIHNlbGYuYmFja2VuZCwgc2VsZi5zeW50aCwg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo c2VsZi5wbGF5ZXJfZmFjdG9yeSA9IGJhY2tlbmQsIHN5bnRoLCBwbGF5ZXJfZmFjdG9yeQogICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgIHNldHRpbmdzID0gYmFja2VuZC5nZXRfc2V0dGluZ3MoKQogICAgICAgIHNlbGYudm9pY2Vf
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo a2V5ID0gc3RyKHNldHRpbmdzLmdldCgidm9pY2Vfa2V5IiwgImVkZ2VfZ3V5IikpCiAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aWYgc2VsZi52b2ljZV9rZXkgbm90IGluIFZPSUNFX0JZX0tFWTogc2VsZi52b2ljZV9rZXkgPSAi
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZWRnZV9ndXkiCiAgICAgICAgc2VsZi5rb2tvcm9fbWV0aG9kID0gc2V0dGluZ3MuZ2V0KCJrb2tv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cm9fbWV0aG9kIiwgImVuZ2luZSIpCiAgICAgICAgaWYgc2VsZi5rb2tvcm9fbWV0aG9kIG5vdCBp
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo biAoImVuZ2luZSIsICJzdHJlYW0iKTogc2VsZi5rb2tvcm9fbWV0aG9kID0gImVuZ2luZSIKICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICBzZWxmLmtva29yb19tb2RlbCA9IHNldHRpbmdzLmdldCgia29rb3JvX21vZGVsIiwgInN0
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo YW5kYXJkIikKICAgICAgICBpZiBzZWxmLmtva29yb19tb2RlbCBub3QgaW4gKCJzdGFuZGFyZCIs
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICJsaWdodCIpOiBzZWxmLmtva29yb19tb2RlbCA9ICJzdGFuZGFyZCIKICAgICAgICBzZWxmLmtv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo a29yb19jcHVfcG93ZXIgPSBzZXR0aW5ncy5nZXQoImtva29yb19jcHVfcG93ZXIiLCBERUZBVUxU
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo X0NQVV9QUk9GSUxFKQogICAgICAgIGlmIHNlbGYua29rb3JvX2NwdV9wb3dlciBub3QgaW4gQ1BV
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo X1BST0ZJTEVTOiBzZWxmLmtva29yb19jcHVfcG93ZXIgPSBERUZBVUxUX0NQVV9QUk9GSUxFCiAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgc2VsZi5fa29rb3JvID0gS29rb3JvRW5naW5lKGJhY2tlbmQuaGVzaGJpbF9kYXRhX2Rp
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ciwgYmFja2VuZC5oZXNobWF0X2RhdGFfZGlyKQogICAgICAgIHNlbGYuX2tva29yby5jb25maWd1
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cmUoc2VsZi5rb2tvcm9fbW9kZWwsIHNlbGYua29rb3JvX2NwdV9wb3dlcikKICAgICAgICBzZWxm
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Ll9rb2tvcm9fYnJva2VuID0gRmFsc2UKICAgICAgICBzZWxmLl9wcmV2aWV3ID0gRmFsc2UKICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAjIG9jcjogT2NyU2VydmljZSAoT0NSIHRleHQgKyBvbmUtcGFnZS1haGVhZCBiYWNrZ3Jv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dW5kIE9DUik7IHNtYXJ0OiBTbWFydFBhdXNlU3RvcmUuJycnLAogICAgICAibmFycmF0b3IgY29u
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo c3RydWN0b3IiKQogICAgcz1yZXBsYWNlX29uZShzLAogICAgICAnICAgICAgICAgICAgc2VsZi5z
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dG9wKClcbiAgICAgICAgICAgIHRyeTpcbiAgICAgICAgICAgICAgICBmcm9tIG5hcnJhdG9yIGlt
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cG9ydCBMaXZlUGxheWVyLCBOYXJyYXRpb24nLAogICAgICAnICAgICAgICAgICAgc2VsZi5zdG9w
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo KClcbiAgICAgICAgICAgIHNlbGYuX2tva29yby5jb25maWd1cmUoc2VsZi5rb2tvcm9fbW9kZWws
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo IHNlbGYua29rb3JvX2NwdV9wb3dlcilcbiAgICAgICAgICAgIHNlbGYuX2tva29yb19icm9rZW4g
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo PSBGYWxzZVxuICAgICAgICAgICAgdHJ5OlxuICAgICAgICAgICAgICAgIGZyb20gbmFycmF0b3Ig
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aW1wb3J0IExpdmVQbGF5ZXIsIE5hcnJhdGlvbicsCiAgICAgICJwbGF5IGVuZ2luZSBjb25maWd1
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cmF0aW9uIikKICAgIHM9cmVwbGFjZV9vbmUocywKICAgICAgJycnICAgICAgICAgICAgICAgIHNl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo c3Npb24gPSBOYXJyYXRpb24oCiAgICAgICAgICAgICAgICAgICAgcGFyYWdyYXBocywgMCwgc2Vs
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Zi5zeW50aCwKICAgICAgICAgICAgICAgICAgICBsYW1iZGEgdGV4dDogVk9JQ0VTWyJmYSIgaWYg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aXNfcGVyc2lhbih0ZXh0KSBlbHNlICJlbiJdLAogICAgICAgICAgICAgICAgICAgIGxhbWJkYTog
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo c2VsZi5zcGVlZCwgcGxheWVyX2ZhY3Rvcnk9c2VsZi5wbGF5ZXJfZmFjdG9yeSBvciBMaXZlUGxh
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo eWVyLAogICAgICAgICAgICAgICAgICAgIHZvbHVtZT1zZWxmLnZvbHVtZSwgd2FpdF9mb3JfbW9y
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZT1UcnVlLCBzZWdtZW50X2N1ZXM9Y3VlcyknJycsCiAgICAgICcnJyAgICAgICAgICAgICAgICBz
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZWxmLl9wcmV2aWV3ID0gRmFsc2UKICAgICAgICAgICAgICAgIHNlc3Npb24gPSBOYXJyYXRpb24o
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo CiAgICAgICAgICAgICAgICAgICAgcGFyYWdyYXBocywgMCwgc2VsZi5fc3ludGhlc2l6ZSwgc2Vs
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Zi5fdm9pY2VfaWRfZm9yLAogICAgICAgICAgICAgICAgICAgIGxhbWJkYTogc2VsZi5zcGVlZCwg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cGxheWVyX2ZhY3Rvcnk9c2VsZi5wbGF5ZXJfZmFjdG9yeSBvciBMaXZlUGxheWVyLAogICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgICAgICAgIGVuZ2luZV9mYWlsZWQ9c2VsZi5fZW5naW5lX2ZhaWxlZCwKICAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgICAgICBzdHJlYW1fc3ludGg9KHNlbGYuX3N0cmVhbV9zeW50aGVzaXplIGlmIHNlbGYu
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo a29rb3JvX21ldGhvZCA9PSAic3RyZWFtIiBlbHNlIE5vbmUpLAogICAgICAgICAgICAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo IHZvbHVtZT1zZWxmLnZvbHVtZSwgd2FpdF9mb3JfbW9yZT1UcnVlLCBzZWdtZW50X2N1ZXM9Y3Vl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cyknJycsCiAgICAgICJuYXJyYXRpb24gc2Vzc2lvbiB3aXJpbmciKQogICAgcz1yZXBsYWNlX29u
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZShzLAogICAgICAnICAgIGRlZiBzZXRfb3B0aW9uKHNlbGYsIG5hbWUsIHZhbHVlKTpcbiAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgd2l0aCBzZWxmLl9sb2NrOlxuICAgICAgICAgICAgaWYgbmFtZSA9PSAic3BlZWQiOicsCiAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICcnJyAgICBkZWYgX3ZvaWNlX2lkX2ZvcihzZWxmLCB0ZXh0KToKICAgICAgICBpZiBpc19w
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZXJzaWFuKHRleHQpOiByZXR1cm4gVk9JQ0VTWyJmYSJdCiAgICAgICAgY2hvaWNlID0gVk9JQ0Vf
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo QllfS0VZLmdldChzZWxmLnZvaWNlX2tleSwgVk9JQ0VfQllfS0VZWyJlZGdlX2d1eSJdKQogICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgIGlmIGNob2ljZVsiZW5naW5lIl0gPT0gImtva29ybyIgYW5kIG5vdCBzZWxmLl9rb2tvcm9f
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo YnJva2VuOgogICAgICAgICAgICByZXR1cm4gZiJrb2tvcm86e2Nob2ljZVsndm9pY2UnXX06e2No
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo b2ljZVsnbGFuZyddfSIKICAgICAgICByZXR1cm4gVk9JQ0VTWyJlbiJdCgogICAgZGVmIF9zeW50
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aGVzaXplKHNlbGYsIHRleHQsIHZvaWNlX2lkLCBzcGVlZCk6CiAgICAgICAgaWYgc3RyKHZvaWNl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo X2lkKS5zdGFydHN3aXRoKCJrb2tvcm86Iik6CiAgICAgICAgICAgIF90YWcsIHZvaWNlLCBsYW5n
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ID0gc3RyKHZvaWNlX2lkKS5zcGxpdCgiOiIsIDIpCiAgICAgICAgICAgIHJldHVybiBzZWxmLl9r
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo b2tvcm8uc3ludGhlc2l6ZSh0ZXh0LCB2b2ljZSwgc3BlZWQsIGxhbmcpCiAgICAgICAgcmV0dXJu
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo IHNlbGYuc3ludGgodGV4dCwgdm9pY2VfaWQsIHNwZWVkKQoKICAgIGRlZiBfc3RyZWFtX3N5bnRo
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZXNpemUoc2VsZiwgdGV4dCwgdm9pY2VfaWQsIHNwZWVkKToKICAgICAgICBpZiBub3Qgc3RyKHZv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aWNlX2lkKS5zdGFydHN3aXRoKCJrb2tvcm86Iik6CiAgICAgICAgICAgIHJhaXNlIFJ1bnRpbWVF
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cnJvcigiS29rb3JvIHN0cmVhbWluZyB3YXMgcmVxdWVzdGVkIGZvciBhIG5vbi1Lb2tvcm8gdm9p
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Y2UuIikKICAgICAgICBfdGFnLCB2b2ljZSwgbGFuZyA9IHN0cih2b2ljZV9pZCkuc3BsaXQoIjoi
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo LCAyKQogICAgICAgIHlpZWxkIGZyb20gc2VsZi5fa29rb3JvLnN5bnRoZXNpemVfc3RyZWFtKHRl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo eHQsIHZvaWNlLCBzcGVlZCwgbGFuZykKCiAgICBkZWYgX2VuZ2luZV9mYWlsZWQoc2VsZiwgZXhj
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo LCB2b2ljZV9pZCk6CiAgICAgICAgaWYgc3RyKHZvaWNlX2lkKS5zdGFydHN3aXRoKCJrb2tvcm86
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Iik6CiAgICAgICAgICAgIHNlbGYuX2tva29yb19icm9rZW4gPSBUcnVlCiAgICAgICAgICAgIHNl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bGYuX25vdGUgPSAiS29rb3JvIGZhaWxlZDsgY29udGludWluZyB3aXRoIENsYXNzaWMgR3V5LiIK
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgICAgICAgcmV0dXJuIFRydWUKICAgICAgICByZXR1cm4gRmFsc2UKCiAgICBkZWYgdm9p
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Y2Vfc2V0dGluZ3Moc2VsZik6CiAgICAgICAgcmV0dXJuIHsib2siOiBUcnVlLCAidm9pY2VzIjog
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Vk9JQ0VfQ0hPSUNFUywgInZvaWNlX2tleSI6IHNlbGYudm9pY2Vfa2V5LAogICAgICAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgImtva29yb19tZXRob2QiOiBzZWxmLmtva29yb19tZXRob2QsICJrb2tvcm9fbW9kZWwiOiBz
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZWxmLmtva29yb19tb2RlbCwKICAgICAgICAgICAgICAgICJrb2tvcm9fY3B1X3Bvd2VyIjogc2Vs
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Zi5rb2tvcm9fY3B1X3Bvd2VyLCAia29rb3JvIjogc2VsZi5fa29rb3JvLnN0YXR1cygpLAogICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgICAgICAgInBlcnNpYW5fdm9pY2UiOiAiRmFyaWQgwrcgZmEtSVItRmFyaWROZXVyYWwi
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo fQoKICAgIGRlZiBwcmV2aWV3X3ZvaWNlKHNlbGYpOgogICAgICAgIHdpdGggc2VsZi5fbG9jazoK
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgICAgICAgc2VsZi5zdG9wKCkKICAgICAgICAgICAgc2VsZi5fa29rb3JvLmNvbmZpZ3Vy
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZShzZWxmLmtva29yb19tb2RlbCwgc2VsZi5rb2tvcm9fY3B1X3Bvd2VyKQogICAgICAgICAgICB0
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cnk6CiAgICAgICAgICAgICAgICBmcm9tIG5hcnJhdG9yIGltcG9ydCBMaXZlUGxheWVyLCBOYXJy
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo YXRpb24KICAgICAgICAgICAgICAgIHNlbGYuX3ByZXZpZXcgPSBUcnVlCiAgICAgICAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICBzZWxmLl9rb2tvcm9fYnJva2VuID0gRmFsc2UKICAgICAgICAgICAgICAgIHNlbGYuX3BhZ2Vf
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Y291bnQgPSAxCiAgICAgICAgICAgICAgICBzZWxmLl9wYWdlcyA9IFswXQogICAgICAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgc2VsZi5fcGRmX21vZGUgPSBGYWxzZQogICAgICAgICAgICAgICAgc2Vzc2lvbiA9IE5hcnJh
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dGlvbigKICAgICAgICAgICAgICAgICAgICBbIkhlbGxvLiBUaGlzIGlzIGEgcHJldmlldyBvZiB0
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aGUgc2VsZWN0ZWQgSGVzaG1hdCB2b2ljZS4iXSwgMCwKICAgICAgICAgICAgICAgICAgICBzZWxm
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Ll9zeW50aGVzaXplLCBzZWxmLl92b2ljZV9pZF9mb3IsIGxhbWJkYTogc2VsZi5zcGVlZCwKICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgICAgICAgICAgICBwbGF5ZXJfZmFjdG9yeT1zZWxmLnBsYXllcl9mYWN0b3J5IG9yIExp
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dmVQbGF5ZXIsCiAgICAgICAgICAgICAgICAgICAgZW5naW5lX2ZhaWxlZD1zZWxmLl9lbmdpbmVf
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZmFpbGVkLAogICAgICAgICAgICAgICAgICAgIHN0cmVhbV9zeW50aD0oc2VsZi5fc3RyZWFtX3N5
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bnRoZXNpemUgaWYgc2VsZi5rb2tvcm9fbWV0aG9kID09ICJzdHJlYW0iIGVsc2UgTm9uZSksCiAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgICAgICAgICAgICAgdm9sdW1lPXNlbGYudm9sdW1lLCB3YWl0X2Zvcl9tb3JlPUZhbHNl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo KQogICAgICAgICAgICAgICAgc2Vzc2lvbi5zdGFydCgpCiAgICAgICAgICAgICAgICBzZWxmLl9z
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZXNzaW9uID0gc2Vzc2lvbgogICAgICAgICAgICAgICAgcmV0dXJuIHNlbGYuc3RhdHVzKCkKICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgICAgZXhjZXB0IEV4Y2VwdGlvbiBhcyBleGM6CiAgICAgICAgICAgICAgICBzZWxmLl9w
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cmV2aWV3ID0gRmFsc2UKICAgICAgICAgICAgICAgIHJldHVybiB7Im9rIjogRmFsc2UsICJlcnJv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ciI6IHN0cihleGMpfQoKICAgIGRlZiBzaHV0ZG93bl92b2ljZV9lbmdpbmUoc2VsZik6CiAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgc2VsZi5fa29rb3JvLnNodXRkb3duKCkKICAgICAgICByZXR1cm4geyJvayI6IFRydWV9Cgog
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgZGVmIHNldF9vcHRpb24oc2VsZiwgbmFtZSwgdmFsdWUpOgogICAgICAgIHdpdGggc2VsZi5f
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bG9jazoKICAgICAgICAgICAgaWYgbmFtZSA9PSAic3BlZWQiOicnJywKICAgICAgInZvaWNlIHN5
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bnRoZXNpcyBhbmQgcHJldmlldyBtZXRob2RzIikKICAgIHM9cmVwbGFjZV9vbmUocywKICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo JycnICAgICAgICAgICAgZWxpZiBuYW1lID09ICJ2b2x1bWUiOgogICAgICAgICAgICAgICAgc2Vs
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Zi52b2x1bWUgPSBtYXgoMC4wLCBtaW4oMS4wLCBmbG9hdCh2YWx1ZSkpKQogICAgICAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgaWYgc2VsZi5fc2Vzc2lvbjoKICAgICAgICAgICAgICAgICAgICBzZWxmLl9zZXNzaW9uLnNl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dF92b2x1bWUoc2VsZi52b2x1bWUpCiAgICAgICAgICAgIGVsc2U6CiAgICAgICAgICAgICAgICBy
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZXR1cm4geyJvayI6IEZhbHNlLCAiZXJyb3IiOiAiVW5zdXBwb3J0ZWQgb3B0aW9uLiJ9JycnLAog
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAnJycgICAgICAgICAgICBlbGlmIG5hbWUgPT0gInZvbHVtZSI6CiAgICAgICAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICBzZWxmLnZvbHVtZSA9IG1heCgwLjAsIG1pbigxLjAsIGZsb2F0KHZhbHVlKSkpCiAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgICBpZiBzZWxmLl9zZXNzaW9uOiBzZWxmLl9zZXNzaW9uLnNldF92b2x1bWUoc2VsZi52
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo b2x1bWUpCiAgICAgICAgICAgIGVsaWYgbmFtZSA9PSAidm9pY2UiOgogICAgICAgICAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo a2V5ID0gc3RyKHZhbHVlKQogICAgICAgICAgICAgICAgaWYga2V5IG5vdCBpbiBWT0lDRV9CWV9L
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo RVk6IHJldHVybiB7Im9rIjogRmFsc2UsICJlcnJvciI6ICJVbmtub3duIHZvaWNlIHNlbGVjdGlv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bi4ifQogICAgICAgICAgICAgICAgc2VsZi52b2ljZV9rZXkgPSBrZXk7IHNlbGYuX2tva29yb19i
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cm9rZW4gPSBGYWxzZQogICAgICAgICAgICAgICAgc2VsZi5iYWNrZW5kLnNhdmVfc2V0dGluZygi
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dm9pY2Vfa2V5Iiwga2V5KQogICAgICAgICAgICBlbGlmIG5hbWUgPT0gImVuZ2luZV9tb2RlIjoK
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgICAgICAgICAgIG1vZGUgPSBzdHIodmFsdWUpCiAgICAgICAgICAgICAgICBpZiBtb2Rl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo IG5vdCBpbiAoInN0YW5kYXJkIiwgInN0cmVhbWluZyIpOiByZXR1cm4geyJvayI6IEZhbHNlLCAi
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZXJyb3IiOiAiVW5rbm93biBnZW5lcmF0aW9uIG1vZGUuIn0KICAgICAgICAgICAgICAgIHNlbGYu
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo a29rb3JvX21ldGhvZCA9ICJzdHJlYW0iIGlmIG1vZGUgPT0gInN0cmVhbWluZyIgZWxzZSAiZW5n
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aW5lIgogICAgICAgICAgICAgICAgc2VsZi5iYWNrZW5kLnNhdmVfc2V0dGluZygia29rb3JvX21l
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dGhvZCIsIHNlbGYua29rb3JvX21ldGhvZCkKICAgICAgICAgICAgZWxpZiBuYW1lID09ICJtb2Rl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bF9xdWFsaXR5IjoKICAgICAgICAgICAgICAgIHF1YWxpdHkgPSBzdHIodmFsdWUpCiAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgICBpZiBxdWFsaXR5IG5vdCBpbiAoInN0YW5kYXJkIiwgImxpZ2h0Iik6IHJldHVybiB7
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Im9rIjogRmFsc2UsICJlcnJvciI6ICJVbmtub3duIG1vZGVsIHF1YWxpdHkuIn0KICAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgIHNlbGYua29rb3JvX21vZGVsID0gcXVhbGl0eQogICAgICAgICAgICAgICAgaWYgc2Vs
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Zi5fc2Vzc2lvbiBpcyBOb25lOiBzZWxmLl9rb2tvcm8uY29uZmlndXJlKHF1YWxpdHksIHNlbGYu
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo a29rb3JvX2NwdV9wb3dlcikKICAgICAgICAgICAgICAgIHNlbGYuYmFja2VuZC5zYXZlX3NldHRp
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bmcoImtva29yb19tb2RlbCIsIHF1YWxpdHkpCiAgICAgICAgICAgIGVsaWYgbmFtZSA9PSAiY3B1
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo X3Bvd2VyIjoKICAgICAgICAgICAgICAgIHByb2ZpbGUgPSBzdHIodmFsdWUpCiAgICAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICBpZiBwcm9maWxlIG5vdCBpbiBDUFVfUFJPRklMRVM6IHJldHVybiB7Im9rIjogRmFsc2Us
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICJlcnJvciI6ICJVbmtub3duIENQVSBwcm9maWxlLiJ9CiAgICAgICAgICAgICAgICBzZWxmLmtv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo a29yb19jcHVfcG93ZXIgPSBwcm9maWxlCiAgICAgICAgICAgICAgICBpZiBzZWxmLl9zZXNzaW9u
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo IGlzIE5vbmU6IHNlbGYuX2tva29yby5jb25maWd1cmUoc2VsZi5rb2tvcm9fbW9kZWwsIHByb2Zp
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bGUpCiAgICAgICAgICAgICAgICBzZWxmLmJhY2tlbmQuc2F2ZV9zZXR0aW5nKCJrb2tvcm9fY3B1
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo X3Bvd2VyIiwgcHJvZmlsZSkKICAgICAgICAgICAgZWxzZToKICAgICAgICAgICAgICAgIHJldHVy
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo biB7Im9rIjogRmFsc2UsICJlcnJvciI6ICJVbnN1cHBvcnRlZCBvcHRpb24uIn0nJycsCiAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICJ2b2ljZSBvcHRpb25zIikKICAgIHM9cmVwbGFjZV9vbmUocywKICAgICAgJyAgICBkZWYgbmFy
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cmF0b3JfaGlnaGxpZ2h0KHNlbGYsIGVuYWJsZWQ9Tm9uZSk6IHJldHVybiBzZWxmLl9uYXJyYXRv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ci5zZXRfaGlnaGxpZ2h0KGVuYWJsZWQpXG5cbiAgICBkZWYgb3Blbl9ib29rKHNlbGYsIGJvb2tf
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aWQpOicsCiAgICAgICcnJyAgICBkZWYgbmFycmF0b3JfaGlnaGxpZ2h0KHNlbGYsIGVuYWJsZWQ9
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Tm9uZSk6IHJldHVybiBzZWxmLl9uYXJyYXRvci5zZXRfaGlnaGxpZ2h0KGVuYWJsZWQpCiAgICBk
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZWYgbmFycmF0b3Jfdm9pY2Vfc2V0dGluZ3Moc2VsZik6IHJldHVybiBzZWxmLl9uYXJyYXRvci52
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo b2ljZV9zZXR0aW5ncygpCiAgICBkZWYgbmFycmF0b3JfcHJldmlld192b2ljZShzZWxmKTogcmV0
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dXJuIHNlbGYuX25hcnJhdG9yLnByZXZpZXdfdm9pY2UoKQogICAgZGVmIG5hcnJhdG9yX3NodXRk
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo b3duX3ZvaWNlX2VuZ2luZShzZWxmKTogcmV0dXJuIHNlbGYuX25hcnJhdG9yLnNodXRkb3duX3Zv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aWNlX2VuZ2luZSgpCgogICAgZGVmIG9wZW5fYm9vayhzZWxmLCBib29rX2lkKTonJycsCiAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICJ2b2ljZSBBUEkgZW5kcG9pbnRzIikKICAgIGVkaXRzW3BdPXMKCiAgICBwPVJPT1QvInVpL2lu
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZGV4Lmh0bWwiO3M9cC5yZWFkX3RleHQoZW5jb2Rpbmc9InV0Zi04IikKICAgIG9sZD0nJycgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgPGRpdiBjbGFzcz0ic2VjdGlvbnJvdyI+CiAgICAgICAgICAgIDxoMz5Wb2ljZTwvaDM+
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo CiAgICAgICAgICAgIDxzcGFuIGNsYXNzPSJjb3VudCI+RWRnZSBUVFMgwrcgb25saW5lPC9zcGFu
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo PgogICAgICAgICAgPC9kaXY+CgogICAgICAgICAgPGRpdiBjbGFzcz0idm9pY2VpdGVtIj4KICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgICAgPGRpdj4KICAgICAgICAgICAgICA8c3Ryb25nPkVuZ2xpc2g8L3N0cm9uZz4KICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgICAgICA8c21hbGw+R3V5IMK3IGVuLVVTLUd1eU5ldXJhbDwvc21hbGw+CiAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgIDwvZGl2PgogICAgICAgICAgPC9kaXY+CgogICAgICAgICAgPGRpdiBjbGFzcz0idm9pY2Vp
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dGVtIj4KICAgICAgICAgICAgPGRpdj4KICAgICAgICAgICAgICA8c3Ryb25nPlBlcnNpYW48L3N0
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cm9uZz4KICAgICAgICAgICAgICA8c21hbGw+RmFyaWQgwrcgZmEtSVItRmFyaWROZXVyYWw8L3Nt
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo YWxsPgogICAgICAgICAgICA8L2Rpdj4KICAgICAgICAgIDwvZGl2PgoKICAgICAgICAgIDxkaXYg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Y2xhc3M9ImRpdmlkZXIiPjwvZGl2PicnJwogICAgbmV3PScnJyAgICAgICAgICA8ZGl2IGNsYXNz
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo PSJzZWN0aW9ucm93Ij48aDM+Vm9pY2U8L2gzPjxzcGFuIGNsYXNzPSJjb3VudCIgaWQ9InZvaWNl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo RW5naW5lU3RhdHVzIj5DaGVja2luZyB2b2ljZSBlbmdpbmXigKY8L3NwYW4+PC9kaXY+CiAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICA8ZGl2IGNsYXNzPSJ2b2ljZS1zZXR0aW5nLXJvdyI+CiAgICAgICAgICAgIDxsYWJlbCBm
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo b3I9InZvaWNlQ2hvaWNlIj5FbmdsaXNoIHZvaWNlPC9sYWJlbD4KICAgICAgICAgICAgPGRpdiBj
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bGFzcz0idm9pY2UtY2hvaWNlLWNvbnRyb2xzIj4KICAgICAgICAgICAgICA8c2VsZWN0IGNsYXNz
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo PSJzbWFsbHNlbGVjdCB2b2ljZS1zZWxlY3QiIGlkPSJ2b2ljZUNob2ljZSIgYXJpYS1sYWJlbD0i
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo RW5nbGlzaCBuYXJyYXRpb24gdm9pY2UiPgogICAgICAgICAgICAgICAgPG9wdGlvbiB2YWx1ZT0i
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZWRnZV9ndXkiPkNsYXNzaWMgwrcgR3V5IChvbmxpbmUpPC9vcHRpb24+CiAgICAgICAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICA8b3B0aW9uIHZhbHVlPSJoZWFydCI+SGVhcnQgwrcgZmVtYWxlLCBVUzwvb3B0aW9uPjxvcHRp
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo b24gdmFsdWU9ImJlbGxhIj5CZWxsYSDCtyBmZW1hbGUsIFVTPC9vcHRpb24+CiAgICAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICA8b3B0aW9uIHZhbHVlPSJuaWNvbGUiPk5pY29sZSDCtyBmZW1hbGUsIFVTPC9vcHRpb24+
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo PG9wdGlvbiB2YWx1ZT0ibGlhbSI+TGlhbSDCtyBtYWxlLCBVUzwvb3B0aW9uPgogICAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgPG9wdGlvbiB2YWx1ZT0ibWljaGFlbCI+TWljaGFlbCDCtyBtYWxlLCBVUzwvb3B0aW9u
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo PjxvcHRpb24gdmFsdWU9Im9ueXgiPk9ueXggwrcgbWFsZSwgVVM8L29wdGlvbj4KICAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgIDxvcHRpb24gdmFsdWU9InB1Y2siPlB1Y2sgwrcgbWFsZSwgVVM8L29wdGlvbj48b3B0
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aW9uIHZhbHVlPSJmYWJsZSI+RmFibGUgwrcgbWFsZSwgVUs8L29wdGlvbj4KICAgICAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICA8L3NlbGVjdD4KICAgICAgICAgICAgICA8YnV0dG9uIGNsYXNzPSJidG4gc21hbGwiIGlkPSJ2
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo b2ljZVByZXZpZXciIHR5cGU9ImJ1dHRvbiI+4pa2IFByZXZpZXc8L2J1dHRvbj4KICAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgPC9kaXY+CiAgICAgICAgICA8L2Rpdj4KICAgICAgICAgIDxkaXYgY2xhc3M9InZvaWNlaXRl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bSI+PGRpdj48c3Ryb25nPlBlcnNpYW48L3N0cm9uZz48c21hbGw+RmFyaWQgwrcgZmEtSVItRmFy
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aWROZXVyYWwgwrcgc2VsZWN0ZWQgYXV0b21hdGljYWxseSBmb3IgUGVyc2lhbiB0ZXh0PC9zbWFs
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bD48L2Rpdj48L2Rpdj4KICAgICAgICAgIDxkaXYgY2xhc3M9ImZvb3RlcmhpbnQiIGlkPSJ2b2lj
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZUZpbGVzU3RhdHVzIj5DaGVja2luZyB0aGUgZXhpc3RpbmcgSGVzaGJpbCB2b2ljZSBmaWxlc+KA
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo pjwvZGl2PgogICAgICAgICAgPGRpdiBjbGFzcz0iZGl2aWRlciI+PC9kaXY+CiAgICAgICAgICA8
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZGl2IGNsYXNzPSJzZWN0aW9ucm93Ij48aDM+RW5naW5lPC9oMz48c3BhbiBjbGFzcz0iY291bnQi
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Pktva29ybyDCtyBsb2NhbDwvc3Bhbj48L2Rpdj4KICAgICAgICAgIDxkaXYgY2xhc3M9InZvaWNl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo LXNldHRpbmctcm93Ij48bGFiZWwgZm9yPSJrb2tvcm9Nb2RlIj5HZW5lcmF0aW9uIG1vZGU8L2xh
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo YmVsPgogICAgICAgICAgICA8c2VsZWN0IGNsYXNzPSJzbWFsbHNlbGVjdCIgaWQ9Imtva29yb01v
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZGUiPjxvcHRpb24gdmFsdWU9InN0YW5kYXJkIj5TdGFuZGFyZDwvb3B0aW9uPjxvcHRpb24gdmFs
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dWU9InN0cmVhbWluZyI+U3RyZWFtaW5nPC9vcHRpb24+PC9zZWxlY3Q+PC9kaXY+CiAgICAgICAg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICA8ZGl2IGNsYXNzPSJ2b2ljZS1zZXR0aW5nLXJvdyI+PGxhYmVsIGZvcj0ia29rb3JvUXVhbGl0
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo eSI+Vm9pY2UgbW9kZWw8L2xhYmVsPgogICAgICAgICAgICA8c2VsZWN0IGNsYXNzPSJzbWFsbHNl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bGVjdCIgaWQ9Imtva29yb1F1YWxpdHkiPjxvcHRpb24gdmFsdWU9InN0YW5kYXJkIj5TdGFuZGFy
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZCBxdWFsaXR5PC9vcHRpb24+PG9wdGlvbiB2YWx1ZT0ibGlnaHQiPkxpZ2h0IChzbWFsbGVyIG1v
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZGVsKTwvb3B0aW9uPjwvc2VsZWN0PjwvZGl2PgogICAgICAgICAgPGRpdiBjbGFzcz0idm9pY2Ut
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo c2V0dGluZy1yb3ciPjxsYWJlbCBmb3I9Imtva29yb0NwdVBvd2VyIj5DUFUgcGVyZm9ybWFuY2U8
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo L2xhYmVsPgogICAgICAgICAgICA8c2VsZWN0IGNsYXNzPSJzbWFsbHNlbGVjdCIgaWQ9Imtva29y
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo b0NwdVBvd2VyIj4KICAgICAgICAgICAgICA8b3B0aW9uPlNpbGVudCAoMSBDUFUgdGhyZWFkICsg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cG93ZXIgc2F2aW5nKTwvb3B0aW9uPjxvcHRpb24+UXVpZXQgKDIgQ1BVIHRocmVhZHMpPC9vcHRp
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo b24+CiAgICAgICAgICAgICAgPG9wdGlvbj5CYWxhbmNlZCAoNCBDUFUgdGhyZWFkcyk8L29wdGlv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bj48b3B0aW9uPkZhc3QgKGFsbCBDUFUgdGhyZWFkcyk8L29wdGlvbj4KICAgICAgICAgICAgPC9z
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZWxlY3Q+PC9kaXY+CiAgICAgICAgICA8ZGl2IGNsYXNzPSJmb290ZXJoaW50IiBpZD0ia29rb3Jv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo TW9kZUhpbnQiPlN0YW5kYXJkIHByZXBhcmVzIGEgY29tcGxldGUgc2VnbWVudC4gU3RyZWFtaW5n
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo IHBsYXlzIGJhdGNoZXMgYXMgS29rb3JvIGdlbmVyYXRlcyB0aGVtLiBFbmdpbmUgc2V0dGluZ3Mg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo YXBwbHkgdG8gdGhlIG5leHQgcGxheWJhY2sgc2Vzc2lvbi48L2Rpdj4KICAgICAgICAgIDxkaXYg
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Y2xhc3M9ImRpdmlkZXIiPjwvZGl2PicnJwogICAgZWRpdHNbcF09cmVwbGFjZV9vbmUocyxvbGQs
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bmV3LCJBdWRpbyBWb2ljZSBzZWN0aW9uIikKCiAgICBwPVJPT1QvInVpL25hcnJhdG9yLmpzIjtz
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo PXAucmVhZF90ZXh0KGVuY29kaW5nPSJ1dGYtOCIpCiAgICBvbGQ9Im9wdGlvbignbmFycmF0b3JW
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo b2x1bWUnLCduYXJyYXRvclZvbHVtZVZhbHVlJywndm9sdW1lJyx2PT5NYXRoLnJvdW5kKHYqMTAw
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo KSsnJScpO1xuZG9jdW1lbnQucXVlcnlTZWxlY3RvcignLm5hdltkYXRhLXBhZ2U9XCJhdWRpb1wi
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo XScpLmFkZEV2ZW50TGlzdGVuZXIoJ2NsaWNrJyxwb2xsKTtcbn0pKCk7IgogICAgbmV3PScnJ29w
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dGlvbignbmFycmF0b3JWb2x1bWUnLCduYXJyYXRvclZvbHVtZVZhbHVlJywndm9sdW1lJyx2PT5N
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo YXRoLnJvdW5kKHYqMTAwKSsnJScpOwphc3luYyBmdW5jdGlvbiBsb2FkVm9pY2VTZXR0aW5ncygp
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ewogdHJ5ewogIGNvbnN0IHI9YXdhaXQgY2FsbEFwaSgnbmFycmF0b3Jfdm9pY2Vfc2V0dGluZ3Mn
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo KTtpZighcj8ub2spcmV0dXJuOwogICQoJ3ZvaWNlQ2hvaWNlJykudmFsdWU9ci52b2ljZV9rZXl8
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo fCdlZGdlX2d1eSc7CiAgJCgna29rb3JvTW9kZScpLnZhbHVlPXIua29rb3JvX21ldGhvZD09PSdz
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dHJlYW0nPydzdHJlYW1pbmcnOidzdGFuZGFyZCc7CiAgJCgna29rb3JvUXVhbGl0eScpLnZhbHVl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo PXIua29rb3JvX21vZGVsfHwnc3RhbmRhcmQnOwogICQoJ2tva29yb0NwdVBvd2VyJykudmFsdWU9
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ci5rb2tvcm9fY3B1X3Bvd2VyfHwnUXVpZXQgKDIgQ1BVIHRocmVhZHMpJzsKICBjb25zdCBrPXIu
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo a29rb3JvfHx7fTsKICAkKCd2b2ljZUVuZ2luZVN0YXR1cycpLnRleHRDb250ZW50PWsucmVhZHk/
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo J0tva29ybyByZWFkeSc6J0tva29ybyBub3QgcmVhZHknOwogICQoJ3ZvaWNlRmlsZXNTdGF0dXMn
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo KS50ZXh0Q29udGVudD1rLnJlYWR5CiAgID9gS29rb3JvIG1vZGVscyBkZXRlY3RlZCDCtyAke2su
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bW9kZWx9IMK3IHNoYXJlZCBIZXNoYmlsIGZpbGVzYAogICA6KCFrLm1vZGVsX3JlYWR5P2BLb2tv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cm8gbW9kZWwgZmlsZXMgbm90IGZvdW5kIGluICR7ay52b2ljZXNfcGF0aHx8J3RoZSBIZXNoYmls
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo IHZvaWNlcyBmb2xkZXInfS5gCiAgICAgOidLb2tvcm8gUHl0aG9uIHBhY2thZ2VzIHdlcmUgbm90
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo IGZvdW5kIGluIHRoZSBpc29sYXRlZCBlbnZpcm9ubWVudHMuJyk7CiB9Y2F0Y2goZSl7JCgndm9p
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Y2VFbmdpbmVTdGF0dXMnKS50ZXh0Q29udGVudD0nVm9pY2Ugc3RhdHVzIHVuYXZhaWxhYmxlJ30K
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo fQphc3luYyBmdW5jdGlvbiBzZXRWb2ljZU9wdGlvbihuYW1lLHZhbHVlKXsKIHRyeXtjb25zdCBy
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo PWF3YWl0IGNhbGxBcGkoJ25hcnJhdG9yX3NldCcsbmFtZSx2YWx1ZSk7aWYoIXI/Lm9rKXRocm93
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo IG5ldyBFcnJvcihyPy5lcnJvcnx8J0NvdWxkIG5vdCBzYXZlIHNldHRpbmcuJyk7dG9hc3QoJ1Zv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aWNlIHNldHRpbmcgc2F2ZWQuJyl9CiBjYXRjaChlKXt0b2FzdChlLm1lc3NhZ2UpfQp9CiQoJ3Zv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aWNlQ2hvaWNlJykuYWRkRXZlbnRMaXN0ZW5lcignY2hhbmdlJywoKT0+c2V0Vm9pY2VPcHRpb24o
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo J3ZvaWNlJywkKCd2b2ljZUNob2ljZScpLnZhbHVlKSk7CiQoJ2tva29yb01vZGUnKS5hZGRFdmVu
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dExpc3RlbmVyKCdjaGFuZ2UnLCgpPT5zZXRWb2ljZU9wdGlvbignZW5naW5lX21vZGUnLCQoJ2tv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo a29yb01vZGUnKS52YWx1ZSkpOwokKCdrb2tvcm9RdWFsaXR5JykuYWRkRXZlbnRMaXN0ZW5lcign
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Y2hhbmdlJywoKT0+c2V0Vm9pY2VPcHRpb24oJ21vZGVsX3F1YWxpdHknLCQoJ2tva29yb1F1YWxp
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dHknKS52YWx1ZSkpOwokKCdrb2tvcm9DcHVQb3dlcicpLmFkZEV2ZW50TGlzdGVuZXIoJ2NoYW5n
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZScsKCk9PnNldFZvaWNlT3B0aW9uKCdjcHVfcG93ZXInLCQoJ2tva29yb0NwdVBvd2VyJykudmFs
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dWUpKTsKJCgndm9pY2VQcmV2aWV3JykuYWRkRXZlbnRMaXN0ZW5lcignY2xpY2snLGFzeW5jKCk9
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo PnsKIGlmKHN0YXRlIT09J3N0b3BwZWQnKXt0b2FzdCgnU3RvcCBuYXJyYXRpb24gYmVmb3JlIHBy
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZXZpZXdpbmcgYSB2b2ljZS4nKTtyZXR1cm59CiB0cnl7Y29uc3Qgcj1hd2FpdCBjYWxsQXBpKCdu
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo YXJyYXRvcl9wcmV2aWV3X3ZvaWNlJyk7aWYocj8uc3RhdGUpc2hvdyhyKTtlbHNlIGlmKHI/LmVy
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cm9yKXRvYXN0KHIuZXJyb3IpfQogY2F0Y2goZSl7dG9hc3QoZS5tZXNzYWdlKX0KfSk7CndpbmRv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dy5hZGRFdmVudExpc3RlbmVyKCdweXdlYnZpZXdyZWFkeScsbG9hZFZvaWNlU2V0dGluZ3MpOwpk
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo b2N1bWVudC5xdWVyeVNlbGVjdG9yKCcubmF2W2RhdGEtcGFnZT0iYXVkaW8iXScpLmFkZEV2ZW50
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo TGlzdGVuZXIoJ2NsaWNrJywoKT0+e3BvbGwoKTtsb2FkVm9pY2VTZXR0aW5ncygpfSk7Cn0pKCk7
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo JycnCiAgICBlZGl0c1twXT1yZXBsYWNlX29uZShzLG9sZCxuZXcsIkF1ZGlvIFVJIGhhbmRsZXJz
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo IikKCiAgICBwPVJPT1QvInVpL3N0eWxlcy5jc3MiO3M9cC5yZWFkX3RleHQoZW5jb2Rpbmc9InV0
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Zi04IikKICAgIGlmICIvKiBIZXNobWF0IHZvaWNlIGFuZCBlbmdpbmUgc2V0dGluZ3MgKi8iIG5v
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dCBpbiBzOgogICAgICAgIHMrPScnJwoKLyogSGVzaG1hdCB2b2ljZSBhbmQgZW5naW5lIHNldHRp
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bmdzICovCi52b2ljZS1zZXR0aW5nLXJvd3tkaXNwbGF5OmdyaWQ7Z3JpZC10ZW1wbGF0ZS1jb2x1
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bW5zOjE0NXB4IG1pbm1heCgwLDFmcik7YWxpZ24taXRlbXM6Y2VudGVyO2dhcDoxMnB4O3BhZGRp
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo bmc6OHB4IDA7Ym9yZGVyLWJvdHRvbToxcHggc29saWQgdmFyKC0tbGluZSk7Zm9udC1zaXplOjEx
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo cHh9Ci52b2ljZS1zZXR0aW5nLXJvdyBsYWJlbHtjb2xvcjp2YXIoLS1pbmspfQoudm9pY2UtY2hv
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aWNlLWNvbnRyb2xze2Rpc3BsYXk6ZmxleDthbGlnbi1pdGVtczpjZW50ZXI7Z2FwOjdweDttaW4t
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo d2lkdGg6MH0KLnZvaWNlLXNlbGVjdHtmbGV4OjE7bWluLXdpZHRoOjB9Ci52b2ljZS1zZXR0aW5n
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo LXJvdyAuc21hbGxzZWxlY3R7bWF4LXdpZHRoOjEwMCU7bWluLXdpZHRoOjB9Ci5idG4uc21hbGx7
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aGVpZ2h0OjMwcHg7cGFkZGluZzowIDEwcHg7d2hpdGUtc3BhY2U6bm93cmFwfQojdm9pY2VGaWxl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo c1N0YXR1cywja29rb3JvTW9kZUhpbnR7bGluZS1oZWlnaHQ6MS41NX0KQG1lZGlhKG1heC13aWR0
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aDo3MjBweCl7LnZvaWNlLXNldHRpbmctcm93e2dyaWQtdGVtcGxhdGUtY29sdW1uczoxZnI7Z2Fw
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo OjVweH0udm9pY2UtY2hvaWNlLWNvbnRyb2xze3dpZHRoOjEwMCV9fQouZGFya21vZGUgLnZvaWNl
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo LXNldHRpbmctcm93e2JvcmRlci1jb2xvcjp2YXIoLS1saW5lKX0KLmRhcmttb2RlIC52b2ljZS1z
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZXR0aW5nLXJvdyAuc21hbGxzZWxlY3R7YmFja2dyb3VuZDp2YXIoLS1wYW5lbCk7Y29sb3I6dmFy
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo KC0taW5rKTtib3JkZXItY29sb3I6dmFyKC0tbGluZTIpfQouc2VwaWFNb2RlIC52b2ljZS1zZXR0
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aW5nLXJvdyAuc21hbGxzZWxlY3R7YmFja2dyb3VuZDp2YXIoLS1wYW5lbCk7Y29sb3I6dmFyKC0t
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo aW5rKX0KJycnCiAgICBlZGl0c1twXT1zCgogICAgZm9yIHAscyBpbiBlZGl0cy5pdGVtcygpOgog
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ICAgICAgIGlmIHAuc3VmZml4PT0iLnB5IjogY29tcGlsZShzLHN0cihwKSwiZXhlYyIpCiAgICBi
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo YWNrdXA9Uk9PVC8idm9pY2VfaW50ZWdyYXRpb25fYmFja3VwcyIvZGF0ZXRpbWUubm93KCkuc3Ry
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZnRpbWUoIiVZJW0lZF8lSCVNJVMiKQogICAgYmFja3VwLm1rZGlyKHBhcmVudHM9VHJ1ZSxleGlz
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dF9vaz1UcnVlKQogICAgZm9yIHAscyBpbiBlZGl0cy5pdGVtcygpOgogICAgICAgIHNodXRpbC5j
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo b3B5MihwLGJhY2t1cC9wLm5hbWUpCiAgICAgICAgcC53cml0ZV90ZXh0KHMsZW5jb2Rpbmc9InV0
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Zi04IixuZXdsaW5lPSJcbiIpCiAgICBmb3IgbmFtZSBpbiAoImJhY2tlbmQucHkiLCJtYWluLnB5
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo IiwibmFycmF0b3Jfc2VydmljZS5weSIpOgogICAgICAgIHB5X2NvbXBpbGUuY29tcGlsZShzdHIo
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Uk9PVC9uYW1lKSxkb3JhaXNlPVRydWUpCiAgICBwcmludCgiU1VDQ0VTUzogSGVzaG1hdCBWb2lj
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo ZSBhbmQgRW5naW5lIHNldHRpbmdzIGluc3RhbGxlZC4iKQogICAgcHJpbnQoIlVwZGF0ZWQ6Iiwi
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo LCAiLmpvaW4ocC5uYW1lIGZvciBwIGluIGVkaXRzKSkKICAgIHByaW50KCJCYWNrdXBzOiIsYmFj
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo a3VwKQogICAgcHJpbnQoIkF1ZGlvIEV4cG9ydCwgR1BVIHNldHRpbmdzLCByZXF1aXJlbWVudHMu
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo dHh0LCBhbmQgSGVzaGJpbCBmaWxlcyB3ZXJlIG5vdCBjaGFuZ2VkLiIpCgppZiBfX25hbWVfXz09
>> "%PAYLOAD_DIR%\apply_voice_integration.py.b64" echo Il9fbWFpbl9fIjoKICAgIG1haW4oKQo=
certutil -f -decode "%PAYLOAD_DIR%\apply_voice_integration.py.b64" "%PAYLOAD_DIR%\apply_voice_integration.py" >nul
if errorlevel 1 goto decode_error
> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo IiIiSXNvbGF0ZWQgQ1BVIEtva29ybyBlbmdpbmUuIFJlYWRzIGV4aXN0aW5nIEhlc2hiaWwgbW9k
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZWwgZmlsZXMgd2l0aG91dCBtb2RpZnlpbmcgdGhlbS4iIiIKZnJvbSBfX2Z1dHVyZV9fIGltcG9y
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo dCBhbm5vdGF0aW9ucwppbXBvcnQgYmFzZTY0LCBqc29uLCBvcywgcXVldWUsIHN1YnByb2Nlc3Ms
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo IHN5cywgdGhyZWFkaW5nLCB0aW1lCmZyb20gcGF0aGxpYiBpbXBvcnQgUGF0aAoKVk9JQ0VfQ0hP
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo SUNFUyA9IFsKIHsia2V5IjoiZWRnZV9ndXkiLCJuYW1lIjoiQ2xhc3NpYyBHdXkiLCJsYWJlbCI6
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo IkNsYXNzaWMgwrcgR3V5IChvbmxpbmUpIiwiZW5naW5lIjoiZWRnZSIsInZvaWNlIjoiZW4tVVMt
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo R3V5TmV1cmFsIiwibGFuZ3VhZ2UiOiJFbmdsaXNoIn0sCiB7ImtleSI6ImhlYXJ0IiwibmFtZSI6
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo IkhlYXJ0IiwibGFiZWwiOiJIZWFydCDCtyBmZW1hbGUsIFVTIiwiZW5naW5lIjoia29rb3JvIiwi
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo dm9pY2UiOiJhZl9oZWFydCIsImxhbmciOiJlbi11cyIsImxhbmd1YWdlIjoiRW5nbGlzaCJ9LAog
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo eyJrZXkiOiJiZWxsYSIsIm5hbWUiOiJCZWxsYSIsImxhYmVsIjoiQmVsbGEgwrcgZmVtYWxlLCBV
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo UyIsImVuZ2luZSI6Imtva29ybyIsInZvaWNlIjoiYWZfYmVsbGEiLCJsYW5nIjoiZW4tdXMiLCJs
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo YW5ndWFnZSI6IkVuZ2xpc2gifSwKIHsia2V5Ijoibmljb2xlIiwibmFtZSI6Ik5pY29sZSIsImxh
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo YmVsIjoiTmljb2xlIMK3IGZlbWFsZSwgVVMiLCJlbmdpbmUiOiJrb2tvcm8iLCJ2b2ljZSI6ImFm
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo X25pY29sZSIsImxhbmciOiJlbi11cyIsImxhbmd1YWdlIjoiRW5nbGlzaCJ9LAogeyJrZXkiOiJs
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo aWFtIiwibmFtZSI6IkxpYW0iLCJsYWJlbCI6IkxpYW0gwrcgbWFsZSwgVVMiLCJlbmdpbmUiOiJr
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo b2tvcm8iLCJ2b2ljZSI6ImFtX2xpYW0iLCJsYW5nIjoiZW4tdXMiLCJsYW5ndWFnZSI6IkVuZ2xp
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo c2gifSwKIHsia2V5IjoibWljaGFlbCIsIm5hbWUiOiJNaWNoYWVsIiwibGFiZWwiOiJNaWNoYWVs
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo IMK3IG1hbGUsIFVTIiwiZW5naW5lIjoia29rb3JvIiwidm9pY2UiOiJhbV9taWNoYWVsIiwibGFu
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZyI6ImVuLXVzIiwibGFuZ3VhZ2UiOiJFbmdsaXNoIn0sCiB7ImtleSI6Im9ueXgiLCJuYW1lIjoi
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo T255eCIsImxhYmVsIjoiT255eCDCtyBtYWxlLCBVUyIsImVuZ2luZSI6Imtva29ybyIsInZvaWNl
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo IjoiYW1fb255eCIsImxhbmciOiJlbi11cyIsImxhbmd1YWdlIjoiRW5nbGlzaCJ9LAogeyJrZXki
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo OiJwdWNrIiwibmFtZSI6IlB1Y2siLCJsYWJlbCI6IlB1Y2sgwrcgbWFsZSwgVVMiLCJlbmdpbmUi
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo OiJrb2tvcm8iLCJ2b2ljZSI6ImFtX3B1Y2siLCJsYW5nIjoiZW4tdXMiLCJsYW5ndWFnZSI6IkVu
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo Z2xpc2gifSwKIHsia2V5IjoiZmFibGUiLCJuYW1lIjoiRmFibGUiLCJsYWJlbCI6IkZhYmxlIMK3
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo IG1hbGUsIFVLIiwiZW5naW5lIjoia29rb3JvIiwidm9pY2UiOiJibV9mYWJsZSIsImxhbmciOiJl
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo bi1nYiIsImxhbmd1YWdlIjoiRW5nbGlzaCJ9LApdClZPSUNFX0JZX0tFWT17dlsia2V5Il06diBm
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo b3IgdiBpbiBWT0lDRV9DSE9JQ0VTfQpDUFVfUFJPRklMRVM9ewogIlNpbGVudCAoMSBDUFUgdGhy
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZWFkICsgcG93ZXIgc2F2aW5nKSI6KDEsVHJ1ZSksCiAiUXVpZXQgKDIgQ1BVIHRocmVhZHMpIjoo
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo MixGYWxzZSksCiAiQmFsYW5jZWQgKDQgQ1BVIHRocmVhZHMpIjooNCxGYWxzZSksCiAiRmFzdCAo
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo YWxsIENQVSB0aHJlYWRzKSI6KDAsRmFsc2UpLAp9CkRFRkFVTFRfQ1BVX1BST0ZJTEU9IlF1aWV0
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ICgyIENQVSB0aHJlYWRzKSIKTU9ERUxTPXsic3RhbmRhcmQiOigia29rb3JvLXYxLjAub25ueCIs
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo MjAwXzAwMF8wMDApLCJsaWdodCI6KCJrb2tvcm8tdjEuMC5pbnQ4Lm9ubngiLDUwXzAwMF8wMDAp
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo fQpWT0lDRV9GSUxFPSgidm9pY2VzLXYxLjAuYmluIiwxMF8wMDBfMDAwKQoKZGVmIF9weXRob25f
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo Y2FuZGlkYXRlcyhwcm9qZWN0LGhlc2hiaWwpOgogcGF0aHM9W3Byb2plY3QvIi5rb2tvcm9fZW52
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo L1NjcmlwdHMvcHl0aG9uLmV4ZSIsaGVzaGJpbC8iLmtva29yb19lbnYvU2NyaXB0cy9weXRob24u
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZXhlIiwKICAgICAgICBQYXRoLmhvbWUoKS8iLmtva29yb19lbnYvU2NyaXB0cy9weXRob24uZXhl
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo IixoZXNoYmlsLyIudmVudi9TY3JpcHRzL3B5dGhvbi5leGUiLAogICAgICAgIHByb2plY3QvIi52
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZW52L1NjcmlwdHMvcHl0aG9uLmV4ZSIsUGF0aChzeXMuZXhlY3V0YWJsZSldCiBzZWVuPXNldCgp
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo CiBmb3IgcCBpbiBwYXRoczoKICBpZiBzdHIocCkuY2FzZWZvbGQoKSBub3QgaW4gc2VlbiBhbmQg
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo cC5pc19maWxlKCk6CiAgIHNlZW4uYWRkKHN0cihwKS5jYXNlZm9sZCgpKTsgeWllbGQgcAoKZGVm
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo IF9oYXNfcGFja2FnZXMocHl0aG9uKToKIHRyeToKICByPXN1YnByb2Nlc3MucnVuKFtzdHIocHl0
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo aG9uKSwiLWMiLCJpbXBvcnQga29rb3JvX29ubngsIG9ubnhydW50aW1lLCBudW1weSJdLAogICAg
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ICBjYXB0dXJlX291dHB1dD1UcnVlLHRpbWVvdXQ9NixjcmVhdGlvbmZsYWdzPTB4MDgwMDAwMDAg
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo aWYgb3MubmFtZT09Im50IiBlbHNlIDApCiAgcmV0dXJuIHIucmV0dXJuY29kZT09MAogZXhjZXB0
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo IEV4Y2VwdGlvbjpyZXR1cm4gRmFsc2UKCmNsYXNzIEtva29yb0VuZ2luZToKIGRlZiBfX2luaXRf
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo XyhzZWxmLGhlc2hiaWxfZGF0YV9kaXIsaGVzaG1hdF9kYXRhX2Rpcik6CiAgc2VsZi5oZXNoYmls
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo PVBhdGgoaGVzaGJpbF9kYXRhX2Rpcik7IHNlbGYuZGF0YT1QYXRoKGhlc2htYXRfZGF0YV9kaXIp
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo CiAgc2VsZi5yb290PVBhdGgoX19maWxlX18pLnJlc29sdmUoKS5wYXJlbnQ7IHNlbGYudm9pY2Vz
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo PXNlbGYuaGVzaGJpbC8idm9pY2VzIgogIHNlbGYud29ya2VyPXNlbGYucm9vdC8ia29rb3JvX3dv
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo cmtlci5weSI7IHNlbGYucXVhbGl0eT0ic3RhbmRhcmQiOyBzZWxmLnByb2ZpbGU9REVGQVVMVF9D
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo UFVfUFJPRklMRQogIHNlbGYucHl0aG9uPU5vbmU7IHNlbGYucHJvYz1Ob25lOyBzZWxmLm1lc3Nh
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo Z2VzPU5vbmU7IHNlbGYubG9jaz10aHJlYWRpbmcuUkxvY2soKQogIHNlbGYubmV4dF9pZD0xOyBz
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZWxmLmFjdGl2ZV9tb2RlbD1Ob25lCiBkZWYgX21vZGVsKHNlbGYpOgogIHJldHVybiBzZWxmLnZv
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo aWNlcy9NT0RFTFNbc2VsZi5xdWFsaXR5XVswXQogZGVmIHN0YXR1cyhzZWxmKToKICBtb2RlbD1z
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZWxmLl9tb2RlbCgpOyB2Zj1zZWxmLnZvaWNlcy9WT0lDRV9GSUxFWzBdCiAgbW9kZWxfb2s9bW9k
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZWwuaXNfZmlsZSgpIGFuZCBtb2RlbC5zdGF0KCkuc3Rfc2l6ZT49TU9ERUxTW3NlbGYucXVhbGl0
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo eV1bMV0KICB2b2ljZV9vaz12Zi5pc19maWxlKCkgYW5kIHZmLnN0YXQoKS5zdF9zaXplPj1WT0lD
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo RV9GSUxFWzFdCiAgcHlfb2s9YW55KF9oYXNfcGFja2FnZXMocCkgZm9yIHAgaW4gX3B5dGhvbl9j
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo YW5kaWRhdGVzKHNlbGYucm9vdCxzZWxmLmhlc2hiaWwpKQogIHJldHVybiB7InJlYWR5Ijpib29s
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo KG1vZGVsX29rIGFuZCB2b2ljZV9vayBhbmQgcHlfb2sgYW5kIHNlbGYud29ya2VyLmlzX2ZpbGUo
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo KSksCiAgICAgICAgICAibW9kZWxfcmVhZHkiOmJvb2wobW9kZWxfb2sgYW5kIHZvaWNlX29rKSwi
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo cHl0aG9uX3JlYWR5Ijpib29sKHB5X29rKSwKICAgICAgICAgICJtb2RlbCI6bW9kZWwubmFtZSwi
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo dm9pY2VzX3BhdGgiOnN0cihzZWxmLnZvaWNlcyl9CiBkZWYgY29uZmlndXJlKHNlbGYscXVhbGl0
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo eT1Ob25lLHByb2ZpbGU9Tm9uZSk6CiAgcXVhbGl0eT1xdWFsaXR5IGlmIHF1YWxpdHkgaW4gTU9E
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo RUxTIGVsc2Ugc2VsZi5xdWFsaXR5CiAgcHJvZmlsZT1wcm9maWxlIGlmIHByb2ZpbGUgaW4gQ1BV
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo X1BST0ZJTEVTIGVsc2Ugc2VsZi5wcm9maWxlCiAgaWYgcXVhbGl0eSE9c2VsZi5xdWFsaXR5IG9y
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo IHByb2ZpbGUhPXNlbGYucHJvZmlsZToKICAgc2VsZi5zaHV0ZG93bigpOyBzZWxmLnF1YWxpdHk9
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo cXVhbGl0eTsgc2VsZi5wcm9maWxlPXByb2ZpbGUKIGRlZiBfZmluZF9weXRob24oc2VsZik6CiAg
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo aWYgc2VsZi5weXRob24gYW5kIHNlbGYucHl0aG9uLmlzX2ZpbGUoKSBhbmQgX2hhc19wYWNrYWdl
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo cyhzZWxmLnB5dGhvbik6cmV0dXJuIHNlbGYucHl0aG9uCiAgZm9yIHAgaW4gX3B5dGhvbl9jYW5k
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo aWRhdGVzKHNlbGYucm9vdCxzZWxmLmhlc2hiaWwpOgogICBpZiBfaGFzX3BhY2thZ2VzKHApOnNl
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo bGYucHl0aG9uPXA7cmV0dXJuIHAKICByYWlzZSBSdW50aW1lRXJyb3IoIktva29ybyBwYWNrYWdl
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo cyBhcmUgbm90IGluc3RhbGxlZCBpbiAua29rb3JvX2VudiwgdGhlIEhlc2hiaWwgZW52aXJvbm1l
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo bnQsIG9yIEhlc2htYXQgLnZlbnYuIikKIGRlZiBfYWxpdmUoc2VsZik6cmV0dXJuIHNlbGYucHJv
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo YyBpcyBub3QgTm9uZSBhbmQgc2VsZi5wcm9jLnBvbGwoKSBpcyBOb25lCiBkZWYgX3JlYWRlcihz
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZWxmLHByb2MscSk6CiAgdHJ5OgogICBmb3IgbGluZSBpbiBwcm9jLnN0ZG91dDoKICAgIHRyeToK
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ICAgICBpZiBsaW5lLmxzdHJpcCgpLnN0YXJ0c3dpdGgoInsiKTpxLnB1dChqc29uLmxvYWRzKGxp
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo bmUpKQogICAgZXhjZXB0IFZhbHVlRXJyb3I6cGFzcwogIGZpbmFsbHk6cS5wdXQoTm9uZSkKIGRl
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZiBfc3RhcnQoc2VsZik6CiAgaWYgc2VsZi5fYWxpdmUoKSBhbmQgc2VsZi5hY3RpdmVfbW9kZWw9
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo PXNlbGYuX21vZGVsKCk6cmV0dXJuCiAgc2VsZi5zaHV0ZG93bigpCiAgbW9kZWw9c2VsZi5fbW9k
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZWwoKTsgdm9pY2VzPXNlbGYudm9pY2VzL1ZPSUNFX0ZJTEVbMF0KICBpZiBub3QgbW9kZWwuaXNf
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZmlsZSgpIG9yIG1vZGVsLnN0YXQoKS5zdF9zaXplPE1PREVMU1tzZWxmLnF1YWxpdHldWzFdOgog
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ICByYWlzZSBSdW50aW1lRXJyb3IoZiJLb2tvcm8gbW9kZWwgbWlzc2luZy9pbmNvbXBsZXRlOiB7
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo bW9kZWx9LiIpCiAgaWYgbm90IHZvaWNlcy5pc19maWxlKCkgb3Igdm9pY2VzLnN0YXQoKS5zdF9z
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo aXplPFZPSUNFX0ZJTEVbMV06CiAgIHJhaXNlIFJ1bnRpbWVFcnJvcihmIktva29ybyB2b2ljZSBk
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo YXRhIG1pc3NpbmcvaW5jb21wbGV0ZToge3ZvaWNlc30uIikKICBweT1zZWxmLl9maW5kX3B5dGhv
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo bigpOyB0aHJlYWRzLGVjbz1DUFVfUFJPRklMRVNbc2VsZi5wcm9maWxlXQogIGlmIG5vdCB0aHJl
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo YWRzOnRocmVhZHM9b3MuY3B1X2NvdW50KCkgb3IgNAogIHNlbGYuZGF0YS5ta2RpcihwYXJlbnRz
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo PVRydWUsZXhpc3Rfb2s9VHJ1ZSkKICBsb2c9b3BlbihzZWxmLmRhdGEvImtva29yb193b3JrZXIu
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo bG9nIiwiYSIsZW5jb2Rpbmc9InV0Zi04IikKICBsb2cud3JpdGUoZiJcbj09PSB7dGltZS5jdGlt
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZSgpfSBLb2tvcm8gc3RhcnQgPT09XG4iKTtsb2cuZmx1c2goKQogIHNlbGYucHJvYz1zdWJwcm9j
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZXNzLlBvcGVuKFtzdHIocHkpLHN0cihzZWxmLndvcmtlciksc3RyKG1vZGVsKSxzdHIodm9pY2Vz
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo KSxzdHIodGhyZWFkcyksImVjbyIgaWYgZWNvIGVsc2UgIm5vcm1hbCJdLAogICBzdGRpbj1zdWJw
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo cm9jZXNzLlBJUEUsc3Rkb3V0PXN1YnByb2Nlc3MuUElQRSxzdGRlcnI9bG9nLHRleHQ9VHJ1ZSxl
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo bmNvZGluZz0idXRmLTgiLGJ1ZnNpemU9MSwKICAgY3JlYXRpb25mbGFncz0weDA4MDAwMDAwIGlm
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo IG9zLm5hbWU9PSJudCIgZWxzZSAwKQogIGxvZy5jbG9zZSgpO3NlbGYubWVzc2FnZXM9cXVldWUu
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo UXVldWUoKQogIHRocmVhZGluZy5UaHJlYWQodGFyZ2V0PXNlbGYuX3JlYWRlcixhcmdzPShzZWxm
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo LnByb2Msc2VsZi5tZXNzYWdlcyksZGFlbW9uPVRydWUpLnN0YXJ0KCkKICB0cnk6bXNnPXNlbGYu
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo bWVzc2FnZXMuZ2V0KHRpbWVvdXQ9MjQwKQogIGV4Y2VwdCBxdWV1ZS5FbXB0eTpzZWxmLnNodXRk
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo b3duKCk7cmFpc2UgUnVudGltZUVycm9yKCJLb2tvcm8gc3RhcnR1cCB0aW1lZCBvdXQuIENoZWNr
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo IC5oZXNobWF0L2tva29yb193b3JrZXIubG9nLiIpCiAgaWYgbXNnIGlzIE5vbmUgb3IgbXNnLmdl
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo dCgiZmF0YWwiKSBvciBub3QgbXNnLmdldCgicmVhZHkiKToKICAgZGV0YWlsPShtc2cgb3Ige30p
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo LmdldCgiZmF0YWwiLCJXb3JrZXIgZXhpdGVkIGR1cmluZyBzdGFydHVwLiIpCiAgIHNlbGYuc2h1
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo dGRvd24oKTtyYWlzZSBSdW50aW1lRXJyb3IoIktva29ybyBpbml0aWFsaXphdGlvbiBmYWlsZWQ6
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ICIrc3RyKGRldGFpbClbLTgwMDpdKQogIHNlbGYuYWN0aXZlX21vZGVsPW1vZGVsCiBkZWYgX3Nl
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo bmRfcmVxdWVzdChzZWxmLHBheWxvYWQsdGltZW91dD0zMDApOgogIHNlbGYuX3N0YXJ0KCk7cmlk
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo PXNlbGYubmV4dF9pZDtzZWxmLm5leHRfaWQrPTEKICBzZWxmLnByb2Muc3RkaW4ud3JpdGUoanNv
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo bi5kdW1wcyhkaWN0KHBheWxvYWQsaWQ9cmlkKSxlbnN1cmVfYXNjaWk9RmFsc2UpKyJcbiIpO3Nl
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo bGYucHJvYy5zdGRpbi5mbHVzaCgpCiAgZGVhZGxpbmU9dGltZS5tb25vdG9uaWMoKSt0aW1lb3V0
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo CiAgd2hpbGUgVHJ1ZToKICAgbGVmdD1kZWFkbGluZS10aW1lLm1vbm90b25pYygpCiAgIGlmIGxl
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZnQ8PTA6c2VsZi5zaHV0ZG93bigpO3JhaXNlIFJ1bnRpbWVFcnJvcigiS29rb3JvIHNwZWVjaCBn
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZW5lcmF0aW9uIHRpbWVkIG91dC4iKQogICB0cnk6bT1zZWxmLm1lc3NhZ2VzLmdldCh0aW1lb3V0
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo PW1pbihsZWZ0LDEpKQogICBleGNlcHQgcXVldWUuRW1wdHk6CiAgICBpZiBub3Qgc2VsZi5fYWxp
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo dmUoKTpzZWxmLnNodXRkb3duKCk7cmFpc2UgUnVudGltZUVycm9yKCJLb2tvcm8gd29ya2VyIGV4
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo aXRlZC4iKQogICAgY29udGludWUKICAgaWYgbSBpcyBOb25lOnNlbGYuc2h1dGRvd24oKTtyYWlz
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZSBSdW50aW1lRXJyb3IoIktva29ybyB3b3JrZXIgY2xvc2VkIHVuZXhwZWN0ZWRseS4iKQogICBp
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZiBtLmdldCgiaWQiKT09cmlkOnJldHVybiBtCiBkZWYgc3ludGhlc2l6ZShzZWxmLHRleHQsdm9p
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo Y2Usc3BlZWQsbGFuZyk6CiAgaW1wb3J0IG51bXB5IGFzIG5wCiAgd2l0aCBzZWxmLmxvY2s6CiAg
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo IG09c2VsZi5fc2VuZF9yZXF1ZXN0KHsidGV4dCI6c3RyKHRleHQpLCJ2b2ljZSI6dm9pY2UsInNw
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZWVkIjpmbG9hdChzcGVlZCksImxhbmciOmxhbmcsInN0cmVhbSI6RmFsc2V9KQogICBpZiBtLmdl
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo dCgiZXJyb3IiKTpyYWlzZSBSdW50aW1lRXJyb3Ioc3RyKG1bImVycm9yIl0pWy03MDA6XSkKICAg
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo aWYgbS5nZXQoInNraXAiKTpyYWlzZSBSdW50aW1lRXJyb3IoIktva29ybyByZXR1cm5lZCBubyBh
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo dWRpby4iKQogICByZXR1cm4gbnAuZnJvbWJ1ZmZlcihiYXNlNjQuYjY0ZGVjb2RlKG1bInBjbSJd
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo KSxkdHlwZT0iPGkyIikuYXN0eXBlKG5wLmZsb2F0MzIpLzMyNzY4LjAsaW50KG0uZ2V0KCJyYXRl
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo IiwyNDAwMCkpCiBkZWYgc3ludGhlc2l6ZV9zdHJlYW0oc2VsZix0ZXh0LHZvaWNlLHNwZWVkLGxh
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo bmcpOgogIGltcG9ydCBudW1weSBhcyBucAogIHdpdGggc2VsZi5sb2NrOgogICBzZWxmLl9zdGFy
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo dCgpO3JpZD1zZWxmLm5leHRfaWQ7c2VsZi5uZXh0X2lkKz0xO2RvbmU9RmFsc2UKICAgdHJ5Ogog
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ICAgc2VsZi5wcm9jLnN0ZGluLndyaXRlKGpzb24uZHVtcHMoeyJpZCI6cmlkLCJ0ZXh0IjpzdHIo
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo dGV4dCksInZvaWNlIjp2b2ljZSwic3BlZWQiOmZsb2F0KHNwZWVkKSwibGFuZyI6bGFuZywic3Ry
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZWFtIjpUcnVlfSkrIlxuIikKICAgIHNlbGYucHJvYy5zdGRpbi5mbHVzaCgpO2RlYWRsaW5lPXRp
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo bWUubW9ub3RvbmljKCkrMzAwCiAgICB3aGlsZSBUcnVlOgogICAgIGxlZnQ9ZGVhZGxpbmUtdGlt
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZS5tb25vdG9uaWMoKQogICAgIGlmIGxlZnQ8PTA6c2VsZi5zaHV0ZG93bigpO3JhaXNlIFJ1bnRp
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo bWVFcnJvcigiS29rb3JvIHN0cmVhbWluZyB0aW1lZCBvdXQuIikKICAgICB0cnk6bT1zZWxmLm1l
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo c3NhZ2VzLmdldCh0aW1lb3V0PW1pbihsZWZ0LDEpKQogICAgIGV4Y2VwdCBxdWV1ZS5FbXB0eToK
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ICAgICAgaWYgbm90IHNlbGYuX2FsaXZlKCk6c2VsZi5zaHV0ZG93bigpO3JhaXNlIFJ1bnRpbWVF
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo cnJvcigiS29rb3JvIHdvcmtlciBleGl0ZWQgZHVyaW5nIHN0cmVhbWluZy4iKQogICAgICBjb250
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo aW51ZQogICAgIGlmIG0gaXMgTm9uZTpzZWxmLnNodXRkb3duKCk7cmFpc2UgUnVudGltZUVycm9y
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo KCJLb2tvcm8gd29ya2VyIGNsb3NlZCBkdXJpbmcgc3RyZWFtaW5nLiIpCiAgICAgaWYgbS5nZXQo
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ImlkIikhPXJpZDpjb250aW51ZQogICAgIGlmIG0uZ2V0KCJjaHVuayIpOgogICAgICBhdWRpbz1u
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo cC5mcm9tYnVmZmVyKGJhc2U2NC5iNjRkZWNvZGUobVsicGNtIl0pLGR0eXBlPSI8aTIiKS5hc3R5
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo cGUobnAuZmxvYXQzMikvMzI3NjguMAogICAgICBpZiBhdWRpby5zaXplOnlpZWxkIGF1ZGlvLGlu
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo dChtLmdldCgicmF0ZSIsMjQwMDApKQogICAgIGVsaWYgbS5nZXQoImRvbmUiKSBvciBtLmdldCgi
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo Y2FuY2VsbGVkIik6ZG9uZT1UcnVlO2JyZWFrCiAgICAgZWxpZiBtLmdldCgiZXJyb3IiKTpkb25l
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo PVRydWU7cmFpc2UgUnVudGltZUVycm9yKHN0cihtWyJlcnJvciJdKVstNzAwOl0pCiAgIGZpbmFs
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo bHk6CiAgICBpZiBub3QgZG9uZSBhbmQgc2VsZi5fYWxpdmUoKToKICAgICB0cnk6c2VsZi5wcm9j
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo LnN0ZGluLndyaXRlKGpzb24uZHVtcHMoeyJvcCI6ImNhbmNlbCIsImlkIjpyaWR9KSsiXG4iKTtz
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ZWxmLnByb2Muc3RkaW4uZmx1c2goKQogICAgIGV4Y2VwdCBFeGNlcHRpb246cGFzcwogZGVmIHNo
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo dXRkb3duKHNlbGYpOgogIHAsc2VsZi5wcm9jPXNlbGYucHJvYyxOb25lO3NlbGYubWVzc2FnZXM9
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo Tm9uZTtzZWxmLmFjdGl2ZV9tb2RlbD1Ob25lCiAgaWYgcCBpcyBOb25lOnJldHVybgogIHRyeToK
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo ICAgaWYgcC5wb2xsKCkgaXMgTm9uZTpwLnN0ZGluLndyaXRlKCd7Im9wIjoicXVpdCJ9XG4nKTtw
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo LnN0ZGluLmZsdXNoKCk7cC53YWl0KHRpbWVvdXQ9MikKICBleGNlcHQgRXhjZXB0aW9uOgogICB0
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo cnk6cC5raWxsKCkKICAgZXhjZXB0IEV4Y2VwdGlvbjpwYXNzCiAgZm9yIHBpcGUgaW4gKHAuc3Rk
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo aW4scC5zdGRvdXQpOgogICB0cnk6cGlwZS5jbG9zZSgpCiAgIGV4Y2VwdCBFeGNlcHRpb246cGFz
>> "%PAYLOAD_DIR%\kokoro_engine.py.b64" echo cwo=
certutil -f -decode "%PAYLOAD_DIR%\kokoro_engine.py.b64" "%PAYLOAD_DIR%\kokoro_engine.py" >nul
if errorlevel 1 goto decode_error
> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo IiIiQ1BVLW9ubHkgS29rb3JvIHdvcmtlciBwcm9jZXNzOyBKU09OLWxpbmUgY29udHJvbCwgaW4t
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo bWVtb3J5IFBDTSBhdWRpby4iIiIKaW1wb3J0IHN5cyxvcyxqc29uLGJhc2U2NCxhc3luY2lvLHRy
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo YWNlYmFjayx0aHJlYWRpbmcscXVldWUKaW1wb3J0IG51bXB5IGFzIG5wCgpkZWYgc2VuZChvYmop
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo Ogogc3lzLnN0ZG91dC53cml0ZShqc29uLmR1bXBzKG9iaixlbnN1cmVfYXNjaWk9RmFsc2UpKyJc
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo biIpO3N5cy5zdGRvdXQuZmx1c2goKQoKZGVmIG1haW4oKToKIGlmIGxlbihzeXMuYXJndik8NDpz
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo ZW5kKHsiZmF0YWwiOiJNaXNzaW5nIHdvcmtlciBhcmd1bWVudHMifSk7cmV0dXJuIDIKIG1vZGVs
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo LHZvaWNlcz1zeXMuYXJndlsxXSxzeXMuYXJndlsyXTt0aHJlYWRzPW1heCgxLGludChzeXMuYXJn
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo dlszXSkpO2Vjbz1sZW4oc3lzLmFyZ3YpPjQgYW5kIHN5cy5hcmd2WzRdPT0iZWNvIgogdHJ5Ogog
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo IGlmIGVjbyBhbmQgb3MubmFtZT09Im50IjoKICAgdHJ5OgogICAgaW1wb3J0IGN0eXBlcwogICAg
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo ZnJvbSBjdHlwZXMgaW1wb3J0IHdpbnR5cGVzCiAgICBjbGFzcyBQVChjdHlwZXMuU3RydWN0dXJl
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo KTpfZmllbGRzXz1bKCJWZXJzaW9uIix3aW50eXBlcy5VTE9ORyksKCJDb250cm9sTWFzayIsd2lu
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo dHlwZXMuVUxPTkcpLCgiU3RhdGVNYXNrIix3aW50eXBlcy5VTE9ORyldCiAgICB2PVBUKDEsMSwx
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo KTtjdHlwZXMud2luZGxsLmtlcm5lbDMyLlNldFByb2Nlc3NJbmZvcm1hdGlvbihjdHlwZXMud2lu
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo ZGxsLmtlcm5lbDMyLkdldEN1cnJlbnRQcm9jZXNzKCksNCxjdHlwZXMuYnlyZWYodiksY3R5cGVz
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo LnNpemVvZih2KSkKICAgZXhjZXB0IEV4Y2VwdGlvbjpwYXNzCiAgaW1wb3J0IG9ubnhydW50aW1l
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo IGFzIG9ydAogIGZyb20ga29rb3JvX29ubnggaW1wb3J0IEtva29ybwogIG9wdHM9b3J0LlNlc3Np
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo b25PcHRpb25zKCk7b3B0cy5pbnRyYV9vcF9udW1fdGhyZWFkcz10aHJlYWRzO29wdHMuaW50ZXJf
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo b3BfbnVtX3RocmVhZHM9MQogIGZvciBrZXkgaW4gKCJzZXNzaW9uLmludHJhX29wLmFsbG93X3Nw
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo aW5uaW5nIiwic2Vzc2lvbi5pbnRlcl9vcC5hbGxvd19zcGlubmluZyIpOgogICB0cnk6b3B0cy5h
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo ZGRfc2Vzc2lvbl9jb25maWdfZW50cnkoa2V5LCIwIikKICAgZXhjZXB0IEV4Y2VwdGlvbjpwYXNz
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo CiAgc2Vzc2lvbj1vcnQuSW5mZXJlbmNlU2Vzc2lvbihtb2RlbCxzZXNzX29wdGlvbnM9b3B0cyxw
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo cm92aWRlcnM9WyJDUFVFeGVjdXRpb25Qcm92aWRlciJdKQogIGVuZ2luZT1Lb2tvcm8uZnJvbV9z
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo ZXNzaW9uKHNlc3Npb24sdm9pY2VzKQogIGVuZ2luZS5jcmVhdGUoIkhlbGxvLiIsdm9pY2U9ImFm
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo X2hlYXJ0IixzcGVlZD0xLjAsbGFuZz0iZW4tdXMiKQogIHNlbmQoeyJyZWFkeSI6VHJ1ZX0pCiBl
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo eGNlcHQgQmFzZUV4Y2VwdGlvbjpzZW5kKHsiZmF0YWwiOnRyYWNlYmFjay5mb3JtYXRfZXhjKClb
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo LTEyMDA6XX0pO3JldHVybiAyCiBpbmNvbWluZz1xdWV1ZS5RdWV1ZSgpO2NhbmNlbGxlZD1zZXQo
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo KTtndWFyZD10aHJlYWRpbmcuTG9jaygpCiBkZWYgcmVhZCgpOgogIGZvciBsaW5lIGluIHN5cy5z
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo dGRpbjoKICAgdHJ5OnI9anNvbi5sb2FkcyhsaW5lLnN0cmlwKCkpCiAgIGV4Y2VwdCBFeGNlcHRp
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo b246Y29udGludWUKICAgaWYgci5nZXQoIm9wIik9PSJjYW5jZWwiOgogICAgd2l0aCBndWFyZDpj
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo YW5jZWxsZWQuYWRkKHIuZ2V0KCJpZCIpKQogICBlbHNlOgogICAgaW5jb21pbmcucHV0KHIpCiAg
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo ICBpZiByLmdldCgib3AiKT09InF1aXQiOnJldHVybgogIGluY29taW5nLnB1dChOb25lKQogZGVm
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo IGlzX2NhbmNlbGxlZChyaWQpOgogIHdpdGggZ3VhcmQ6cmV0dXJuIHJpZCBpbiBjYW5jZWxsZWQK
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo IHRocmVhZGluZy5UaHJlYWQodGFyZ2V0PXJlYWQsZGFlbW9uPVRydWUpLnN0YXJ0KCkKIHdoaWxl
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo IFRydWU6CiAgcmVxPWluY29taW5nLmdldCgpCiAgaWYgcmVxIGlzIE5vbmUgb3IgcmVxLmdldCgi
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo b3AiKT09InF1aXQiOnJldHVybiAwCiAgcmlkPXJlcS5nZXQoImlkIikKICB0cnk6CiAgIGlmIHJl
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo cS5nZXQoInN0cmVhbSIpOgogICAgYXN5bmMgZGVmIHN0cmVhbV9pdCgpOgogICAgIHRyeToKICAg
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo ICAgc3RyZWFtPWVuZ2luZS5jcmVhdGVfc3RyZWFtKHJlcVsidGV4dCJdLHZvaWNlPXJlcVsidm9p
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo Y2UiXSxzcGVlZD1mbG9hdChyZXFbInNwZWVkIl0pLGxhbmc9cmVxWyJsYW5nIl0pCiAgICAgIHRy
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo eToKICAgICAgIGFzeW5jIGZvciBzYW1wbGVzLHJhdGUgaW4gc3RyZWFtOgogICAgICAgIGlmIGlz
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo X2NhbmNlbGxlZChyaWQpOmJyZWFrCiAgICAgICAgYXVkaW89bnAuYXNhcnJheShzYW1wbGVzLGR0
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo eXBlPW5wLmZsb2F0MzIpLnJlc2hhcGUoLTEpCiAgICAgICAgaWYgYXVkaW8uc2l6ZToKICAgICAg
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo ICAgcGNtPShucC5jbGlwKGF1ZGlvLC0xLDEpKjMyNzY3KS5hc3R5cGUoIjxpMiIpLnRvYnl0ZXMo
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo KQogICAgICAgICBzZW5kKHsiaWQiOnJpZCwiY2h1bmsiOlRydWUsInJhdGUiOmludChyYXRlKSwi
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo cGNtIjpiYXNlNjQuYjY0ZW5jb2RlKHBjbSkuZGVjb2RlKCJhc2NpaSIpfSkKICAgICAgZmluYWxs
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo eToKICAgICAgIHRyeTphd2FpdCBzdHJlYW0uYWNsb3NlKCkKICAgICAgIGV4Y2VwdCBFeGNlcHRp
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo b246cGFzcwogICAgICBzZW5kKHsiaWQiOnJpZCwiY2FuY2VsbGVkIiBpZiBpc19jYW5jZWxsZWQo
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo cmlkKSBlbHNlICJkb25lIjpUcnVlfSkKICAgICBleGNlcHQgRXhjZXB0aW9uOnNlbmQoeyJpZCI6
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo cmlkLCJlcnJvciI6dHJhY2ViYWNrLmZvcm1hdF9leGMoKVstOTAwOl19KQogICAgIGZpbmFsbHk6
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo CiAgICAgIHdpdGggZ3VhcmQ6Y2FuY2VsbGVkLmRpc2NhcmQocmlkKQogICAgYXN5bmNpby5ydW4o
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo c3RyZWFtX2l0KCkpCiAgIGVsc2U6CiAgICBzYW1wbGVzLHJhdGU9ZW5naW5lLmNyZWF0ZShyZXFb
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo InRleHQiXSx2b2ljZT1yZXFbInZvaWNlIl0sc3BlZWQ9ZmxvYXQocmVxWyJzcGVlZCJdKSxsYW5n
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo PXJlcVsibGFuZyJdKQogICAgYXVkaW89bnAuYXNhcnJheShzYW1wbGVzLGR0eXBlPW5wLmZsb2F0
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo MzIpLnJlc2hhcGUoLTEpCiAgICBpZiBub3QgYXVkaW8uc2l6ZTpzZW5kKHsiaWQiOnJpZCwic2tp
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo cCI6VHJ1ZX0pCiAgICBlbHNlOgogICAgIHBjbT0obnAuY2xpcChhdWRpbywtMSwxKSozMjc2Nyku
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo YXN0eXBlKCI8aTIiKS50b2J5dGVzKCkKICAgICBzZW5kKHsiaWQiOnJpZCwicmF0ZSI6aW50KHJh
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo dGUpLCJwY20iOmJhc2U2NC5iNjRlbmNvZGUocGNtKS5kZWNvZGUoImFzY2lpIil9KQogIGV4Y2Vw
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo dCBFeGNlcHRpb246c2VuZCh7ImlkIjpyaWQsImVycm9yIjp0cmFjZWJhY2suZm9ybWF0X2V4Yygp
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo Wy05MDA6XX0pCgppZiBfX25hbWVfXz09Il9fbWFpbl9fIjpyYWlzZSBTeXN0ZW1FeGl0KG1haW4o
>> "%PAYLOAD_DIR%\kokoro_worker.py.b64" echo KSkK
certutil -f -decode "%PAYLOAD_DIR%\kokoro_worker.py.b64" "%PAYLOAD_DIR%\kokoro_worker.py" >nul
if errorlevel 1 goto decode_error

echo Backing up existing integration helper files, if present...
if exist "%PROJECT_ROOT%apply_voice_integration.py" copy /y "%PROJECT_ROOT%apply_voice_integration.py" "%PROJECT_ROOT%apply_voice_integration.py.before_bat_install.bak" >nul
if exist "%PROJECT_ROOT%kokoro_engine.py" copy /y "%PROJECT_ROOT%kokoro_engine.py" "%PROJECT_ROOT%kokoro_engine.py.before_bat_install.bak" >nul
if exist "%PROJECT_ROOT%kokoro_worker.py" copy /y "%PROJECT_ROOT%kokoro_worker.py" "%PROJECT_ROOT%kokoro_worker.py.before_bat_install.bak" >nul
echo Copying the bundled files into Heshmat...
copy /y "%PAYLOAD_DIR%\apply_voice_integration.py" "%PROJECT_ROOT%apply_voice_integration.py" >nul
if errorlevel 1 goto copy_error
copy /y "%PAYLOAD_DIR%\kokoro_engine.py" "%PROJECT_ROOT%kokoro_engine.py" >nul
if errorlevel 1 goto copy_error
copy /y "%PAYLOAD_DIR%\kokoro_worker.py" "%PROJECT_ROOT%kokoro_worker.py" >nul
if errorlevel 1 goto copy_error

echo Applying the voice integration...
if /i "%PYTHON_KIND%"=="VENV" goto run_venv
if /i "%PYTHON_KIND%"=="PY312" goto run_py312
goto run_python

:run_venv
"%PYTHON_EXE%" "%PROJECT_ROOT%apply_voice_integration.py"
goto run_result

:run_py312
py -3.12 "%PROJECT_ROOT%apply_voice_integration.py"
goto run_result

:run_python
python "%PROJECT_ROOT%apply_voice_integration.py"

:run_result
if errorlevel 1 goto install_error
rmdir /s /q "%PAYLOAD_DIR%" >nul 2>nul
echo.
echo  SUCCESS: Heshmat voice integration installed.
echo  Restart Heshmat, then open the Audio section.
echo  Heshbil voice/model files were reused, not copied or modified.
echo  Audio Export and GPU settings were not changed.
echo.
pause
exit /b 0

:cancelled
echo No project folder was selected. Nothing was changed.
pause
exit /b 1

:bad_project
echo ERROR: This folder does not look like the Heshmat project root.
echo Please select the folder containing main.py, backend.py and narrator_service.py.
pause
exit /b 1

:no_python
echo ERROR: Could not find the Heshmat .venv or Python 3.12.
echo Restore the project .venv or install Python 3.12, then run this installer again.
pause
exit /b 1

:no_certutil
echo ERROR: Windows certutil is not available, so the bundled files cannot be unpacked.
pause
exit /b 1

:payload_error
echo ERROR: Could not create the temporary installer folder.
pause
exit /b 1

:decode_error
echo ERROR: Could not unpack the bundled installation files.
echo No Heshmat source files have been patched.
pause
exit /b 1

:copy_error
echo ERROR: Could not copy an integration file into the Heshmat project folder.
echo Close Heshmat and check folder permissions.
pause
exit /b 1

:install_error
echo.
echo ERROR: The Heshmat source installer reported a problem.
echo Check the error shown above. The original source files have not been patched if an anchor was not found.
rmdir /s /q "%PAYLOAD_DIR%" >nul 2>nul
pause
exit /b 1
