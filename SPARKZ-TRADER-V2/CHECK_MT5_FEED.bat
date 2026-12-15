@echo off
rem SPARKZ TRADER V2 - READ-ONLY check of the gold price feed: MT5 terminal -> price bridge -> SPARKZ server.
rem It never places, changes or closes a trade. Keep MT5 open and logged in, and START_SPARKZ.bat running.
rem Usage:  CHECK_MT5_FEED.bat            checks BRIDGE_SYMBOL from .env (exact name)
rem         CHECK_MT5_FEED.bat XAUUSD     checks that exact symbol name
setlocal
cd /d "%~dp0"
title SPARKZ - gold feed check (read-only)
for %%V in (BRIDGE_SYMBOL BRIDGE_SERVER BRIDGE_UTC_OFFSET) do set "%%V="
where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found. Install Python 3.11 and tick "Add python.exe to PATH".
  goto :end
)
if "%~1"=="" (
  python bridge\check_mt5_feed.py
) else (
  python bridge\check_mt5_feed.py --symbol %1
)
:end
echo.
pause
endlocal
