@echo off
REM Assemble a shareable friend package: share\PoE2ShadeOverlay\ with
REM the exe + YOUR config.json (saved settings/calibration) +
REM templates + digits\ + INSTALL.txt, zipped to
REM PoE2ShadeOverlay-share.zip in this folder.
REM Run this on your Windows PC, in your overlay folder, AFTER
REM building the exe with build.bat.
setlocal
cd /d "%~dp0"

REM --- Find the exe: this folder first, then dist\ -----------------
set "EXE="
if exist "PoE2ShadeOverlay.exe" set "EXE=PoE2ShadeOverlay.exe"
if not defined EXE if exist "dist\PoE2ShadeOverlay.exe" set "EXE=dist\PoE2ShadeOverlay.exe"
if not defined EXE goto :noexe

REM --- Required files ----------------------------------------------
if not exist "config.json" goto :noconfig
if not exist "INSTALL.txt" goto :noinstall

REM --- Warnings for calibration files (package still builds) -------
if not exist "template.png" echo WARNING: template.png missing - friend will have to calibrate the Shade icon.
if not exist "eclipse_active.png" echo WARNING: eclipse_active.png missing - friend will have to calibrate the Eclipse buff icon.
if not exist "digits\*.png" echo WARNING: no digit templates in digits\ - friend will have to calibrate digits 1-7.

REM --- Assemble share\PoE2ShadeOverlay\ ----------------------------
echo Assembling share\PoE2ShadeOverlay\ ...
if exist "share" rmdir /s /q "share"
mkdir "share\PoE2ShadeOverlay\digits"
if errorlevel 1 goto :fail

copy /y "%EXE%" "share\PoE2ShadeOverlay\PoE2ShadeOverlay.exe" >nul
if errorlevel 1 goto :fail
copy /y "config.json" "share\PoE2ShadeOverlay\config.json" >nul
if errorlevel 1 goto :fail
copy /y "INSTALL.txt" "share\PoE2ShadeOverlay\INSTALL.txt" >nul
if errorlevel 1 goto :fail

REM Icon templates, if present
for %%F in (template.png eclipse_active.png eclipse_ready.png eclipse_cooldown.png eclipse_active_skill.png) do (
    if exist "%%F" copy /y "%%F" "share\PoE2ShadeOverlay\%%F" >nul
)

REM Digit templates
if exist "digits\*.png" copy /y "digits\*.png" "share\PoE2ShadeOverlay\digits\" >nul

REM --- Zip it --------------------------------------------------------
echo Zipping to PoE2ShadeOverlay-share.zip ...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Compress-Archive -Path 'share\PoE2ShadeOverlay' -DestinationPath 'PoE2ShadeOverlay-share.zip' -Force"
if errorlevel 1 goto :fail
if not exist "PoE2ShadeOverlay-share.zip" goto :fail

echo.
echo Done: %CD%\PoE2ShadeOverlay-share.zip
echo Send that one zip to your friend. It contains your exe, your
echo saved settings/calibration ^(config.json^), templates, digits
echo and INSTALL.txt. Contents:
dir /s /b "share\PoE2ShadeOverlay"
echo.
pause
exit /b 0

:noexe
echo.
echo ERROR: PoE2ShadeOverlay.exe not found in this folder or dist\.
echo Build it first: double-click build.bat, wait for it to finish,
echo then run this file again.
echo.
pause
exit /b 1

:noconfig
echo.
echo ERROR: config.json not found in this folder.
echo Run this from your overlay folder - the one with your saved
echo settings/calibration ^(next to the exe you normally run^).
echo.
pause
exit /b 1

:noinstall
echo.
echo ERROR: INSTALL.txt not found in this folder.
echo Copy INSTALL.txt from the overlay zip into this folder, then
echo run this file again.
echo.
pause
exit /b 1

:fail
echo.
echo FAILED - see the error above. Common causes: a file is locked
echo ^(quit the running overlay via tray icon -^> Quit^), or
echo PowerShell Compress-Archive is unavailable ^(very old Windows^).
echo.
pause
exit /b 1
