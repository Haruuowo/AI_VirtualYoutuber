@echo off
REM ============================================================================
REM Restart ONLY Luna's brain (AI, voice, eyes). SteamVR and her VRChat stay open
REM and her body idles for the few seconds it takes. Any old brain is closed
REM automatically. Use it after code changes, a crash, or if she gets stuck.
REM (Inside a running Luna console you can also just type: restart)
REM ============================================================================
cd /d "%~dp0"
title Luna AI VTuber - Brain
set LUNA_ARGS=--vr --listen %*
:again
python -u platforms\vrchat\vrchat_luna.py %LUNA_ARGS% --resume
if errorlevel 3 if not errorlevel 4 (
    echo.
    echo [brain] starting a fresh brain - VRChat stays open...
    goto again
)
pause
