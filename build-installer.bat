@echo off
REM Build PoE2ShadeOverlay-Setup-1.2.3.exe (run on Windows).
REM Needs: Python 3.12 (PATH) + Inno Setup 6 (free):
REM   https://jrsoftware.org/isinfo.php
REM Double-click, wait, installer lands in dist\.
setlocal
cd /d "%~dp0"

echo Installing runtime packages + PyInstaller...
py -m pip install -r requirements.txt
if errorlevel 1 goto :fail
py -m pip install pyinstaller
if errorlevel 1 goto :fail

echo Building dist\PoE2ShadeOverlay.exe ...
py -m PyInstaller --noconfirm --clean overlay.spec
if errorlevel 1 goto :fail

set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if exist "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LocalAppData%\Programs\Inno Setup 6\ISCC.exe"
where ISCC.exe >nul 2>nul && set "ISCC=ISCC.exe"
if "%ISCC%"=="" goto :noinno

echo Building installer with %ISCC% ...
"%ISCC%" installer.iss
if errorlevel 1 goto :fail

echo.
echo Done: %CD%\dist\PoE2ShadeOverlay-Setup-1.2.3.exe
echo Upload that file to GitHub Releases (tag v1.2.3) alongside
echo the portable dist\PoE2ShadeOverlay.exe if you like.
echo.
pause
exit /b 0

:noinno
echo.
echo Inno Setup 6 not found. Install it (free) from:
echo   https://jrsoftware.org/isinfo.php
echo then run this file again. The portable exe is already built:
echo   %CD%\dist\PoE2ShadeOverlay.exe
pause
exit /b 1

:fail
echo.
echo Build FAILED - see the error above. Common causes: Python not in
echo PATH (reinstall Python 3.12 ticking "Add python.exe to PATH"), or
echo no internet for pip downloads.
pause
exit /b 1
