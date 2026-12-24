@echo off
REM Build PoE2ShadeOverlay.exe with PyInstaller (run on Windows).
REM Double-click this file, wait a few minutes, exe lands in dist\.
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

echo.
echo Done: %CD%\dist\PoE2ShadeOverlay.exe
echo Close any running overlay first (tray icon -^> Quit), then copy
echo the exe into your existing overlay folder (next to config.json,
echo template.png, eclipse_active.png and digits\) and double-click it.
echo Your calibration carries over - do NOT delete config.json/templates.
echo.
pause
exit /b 0

:fail
echo.
echo Build FAILED - see the error above. Common causes: Python not in
echo PATH (reinstall Python 3.12 ticking "Add python.exe to PATH"), or
echo no internet for pip downloads.
pause
exit /b 1
