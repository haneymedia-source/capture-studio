@echo off
setlocal
title Keep this open - Capture Studio
cd /d "%~dp0"

rem A setup made with a Python version that doesn't fit is started over.
if not exist ".venv\Scripts\python.exe" goto find
set "PY="
call :try .venv\Scripts\python.exe
if not defined PY goto over
fc /b requirements.txt ".venv\ready.txt" >nul 2>&1
if errorlevel 1 goto packages
goto run

:over
echo Starting the setup over with a Python version that fits...
rmdir /s /q ".venv"
if exist ".venv" goto failed

:find
set "PY="
if exist ".python\python\python.exe" call :try .python\python\python.exe
for %%V in (3.13 3.12 3.14 3.11) do call :try py -%%V
call :try python
if defined PY goto make

echo Your computer has no Python version that fits, so Capture Studio is getting its own copy.
echo It goes in this folder only. Any Python you already have stays as it is.
curl -L --fail --retry 3 -o python.part "https://github.com/astral-sh/python-build-standalone/releases/download/20250115/cpython-3.12.8+20250115-x86_64-pc-windows-msvc-install_only.tar.gz"
if errorlevel 1 goto failed
certutil -hashfile python.part SHA256 | findstr /i "86ee8267900240c96369adb2cbc1af8f543f860d2e22be5adb7362f3cbe61059" >nul
if errorlevel 1 goto badcopy
if not exist ".python" mkdir ".python"
tar -xf python.part -C ".python"
if errorlevel 1 goto failed
del python.part
if not exist ".python\python\python.exe" goto failed
set "PY=.python\python\python.exe"

:make
echo Setting up Capture Studio. This happens once and can take a few minutes...
%PY% -m venv .venv
if errorlevel 1 goto failed

:packages
echo Getting the parts it needs...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
copy /y requirements.txt ".venv\ready.txt" >nul

:run
".venv\Scripts\python.exe" app.py %*
if errorlevel 1 pause
exit /b

:badcopy
del python.part
echo The Python copy didn't download correctly.

:failed
echo.
echo Setup didn't finish. Check your internet connection and run this again.
echo If it keeps failing, copy the text above into a new issue on the GitHub page.
echo.
pause
exit /b 1

:try
if defined PY exit /b 0
for /f %%A in ('%* fits.py 2^>nul') do if "%%A"=="fits" set "PY=%*"
exit /b 0
