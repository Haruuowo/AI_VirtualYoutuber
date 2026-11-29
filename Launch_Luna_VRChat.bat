@echo off
cd /d "%~dp0"
set LUNA_ARGS=--vr --listen
python -u platforms\vrchat\vrchat_luna.py %LUNA_ARGS%
:again
REM Typing "restart" in Luna's console exits with code 3 -> fresh brain, VRChat stays open
if errorlevel 3 if not errorlevel 4 (
    echo.
    echo [brain] starting a fresh brain - VRChat stays open...
    python -u platforms\vrchat\vrchat_luna.py %LUNA_ARGS% --resume
    goto again
)
pause
