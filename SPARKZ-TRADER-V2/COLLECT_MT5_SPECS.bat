@echo off
rem SPARKZ TRADER V2 - read the broker's swap and contract specifications from the open MT5 and send them to SPARKZ.
rem READ-ONLY: it never places, changes or closes a trade and does not start the robot or the trading bridge.
rem Needs: MT5 open and logged in, and SPARKZ running (START_SPARKZ.bat) so the report can be saved.
rem Usage:  COLLECT_MT5_SPECS.bat                         symbols from .env SPECS_SYMBOLS, else XAUUSD,BTCUSD,ETHUSD
rem         COLLECT_MT5_SPECS.bat XAUUSDm,BTCUSDm,ETHUSDm   your broker's exact names (Exness adds "m" on some accounts)
setlocal
cd /d "%~dp0"
title SPARKZ - collect MT5 specifications (read-only)
rem only .env counts for the token and server: clear any copy left in this window, never print it
for %%V in (SPARKZ_BRIDGE_TOKEN BRIDGE_SERVER SPECS_SYMBOLS) do set "%%V="

where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found. Install Python 3.11 and tick "Add python.exe to PATH".
  goto :end
)
if not exist ".env" (
  echo No .env yet: run SETUP_SPARKZ.bat once first.
  goto :end
)

rem %* passes every symbol: cmd treats commas as separators, so %1 would be only the first one
if "%~1"=="" (
  python bridge\collect_mt5_specs.py
) else (
  python bridge\collect_mt5_specs.py --symbols %*
)
if errorlevel 1 (
  echo.
  echo Not everything was collected or sent: read the lines above.
) else (
  echo.
  echo Done. See Dashboard - Market assistant - Overnight swap costs.
)

:end
echo.
pause
endlocal
