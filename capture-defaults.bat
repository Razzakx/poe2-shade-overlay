@echo off
REM Bake YOUR current calibration/settings into defaults\ so they
REM become the program defaults: first run in an empty folder seeds
REM config.json + templates + digits from defaults\ (existing user
REM files are never overwritten). Run in your overlay folder, then
REM rebuild the exe with build.bat so the defaults are bundled in.
setlocal
cd /d "%~dp0"

if not exist "config.json" goto :noconfig

if not exist "defaults\digits" mkdir "defaults\digits"
if errorlevel 1 goto :fail

copy /y "config.json" "defaults\default_config.json" >nul
if errorlevel 1 goto :fail
echo Captured config.json -^> defaults\default_config.json

for %%F in (template.png eclipse_active.png eclipse_ready.png eclipse_cooldown.png eclipse_active_skill.png) do (
    if exist "%%F" (
        copy /y "%%F" "defaults\%%F" >nul
        echo Captured %%F -^> defaults\%%F
    ) else (
        echo WARNING: %%F missing - not captured ^(friend recalibrates that icon^).
    )
)

if exist "digits\*.png" (
    copy /y "digits\*.png" "defaults\digits\" >nul
    echo Captured digits\*.png -^> defaults\digits\
) else (
    echo WARNING: no digit templates in digits\ - not captured.
)

echo.
echo Done. Your calibration is now in defaults\.
echo Next: double-click build.bat to rebuild the exe with these
echo defaults bundled in. Anyone running that exe in an empty folder
echo starts with YOUR settings/calibration ^(same resolution/UI scale
echo may work as-is; otherwise they recalibrate in Settings^).
echo For GitHub: commit defaults\ - it is the shared default on
echo purpose. Your personal config.json stays gitignored.
echo.
pause
exit /b 0

:noconfig
echo.
echo ERROR: config.json not found in this folder.
echo Run this from your overlay folder - the one with your saved
echo settings/calibration ^(next to the exe you normally run^).
echo.
pause
exit /b 1

:fail
echo.
echo FAILED - see the error above. Common cause: a file is locked
echo ^(quit the running overlay via tray icon -^> Quit^).
echo.
pause
exit /b 1
