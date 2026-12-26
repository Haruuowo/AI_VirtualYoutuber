@echo off
REM ============================================================================
REM A second window that follows everything Luna logs: radar, eyes, timings,
REM dropped microphone clips, as well as the conversation. Her own console shows
REM the conversation only (LUNA_CONSOLE_VIEW=all in .env puts it all back there).
REM It follows the newest file in data\logs; after a brain restart, run it again.
REM Close the window whenever you like: it only reads.
REM ============================================================================
cd /d "%~dp0"
title Luna - details (everything she logs)
powershell -NoProfile -Command "$f = Get-ChildItem 'data\logs\luna_*.log' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1; if (-not $f) { Write-Host 'No log yet: start Luna first.'; exit 1 }; Write-Host ('Following ' + $f.FullName); Get-Content -LiteralPath $f.FullName -Wait -Tail 40 -Encoding UTF8"
pause
