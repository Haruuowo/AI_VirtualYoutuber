@echo off
REM ============================================================================
REM LUNA VRCHAT LAUNCHER - DESKTOP "LIGHT" MODE (no SteamVR)
REM ============================================================================
REM Same as start_vrchat.bat, but Luna's VRChat (Profile 1) opens in Desktop
REM mode. Lighter on the GPU, but she uses the avatar's built-in emotes instead
REM of live arms and head: no reaching hugs or hand gestures while talking.
REM Use start_vrchat.bat for the full 6-DOF body.
REM ============================================================================
cd /d "%~dp0"
title Luna AI VTuber - Desktop Mode (Profile 1)
set LUNA_ARGS=--listen %*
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
