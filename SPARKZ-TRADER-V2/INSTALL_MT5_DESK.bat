@echo off
rem SPARKZ TRADER V2 - put the SPARKZ_Desk drawing tool into MT5.
rem SPARKZ_Desk only DRAWS the analysis (entry, stop, targets, levels, pattern lines) on your MT5 chart.
rem It contains no trading function: it never opens, changes or closes a trade.
rem What this does: copies bridge\mt5\SPARKZ_Desk.mq5 into the Experts folder of every MT5 on this PC, and saves the
rem SPARKZ bridge token for it in MT5's Common\Files\sparkz_desk.txt (on this PC only; it is never printed).
setlocal
cd /d "%~dp0"
title SPARKZ - install the MT5 drawing tool

if not exist ".env" (
  echo No .env yet: run SETUP_SPARKZ.bat once first.
  goto :end
)
set "MQ=%APPDATA%\MetaQuotes\Terminal"
if not exist "%MQ%" (
  echo MT5 was not found for this Windows user. Open MT5 once, then run this again.
  goto :end
)

set "COPIED="
for /d %%D in ("%MQ%\*") do (
  if exist "%%D\MQL5\Experts" (
    copy /Y "bridge\mt5\SPARKZ_Desk.mq5" "%%D\MQL5\Experts\SPARKZ_Desk.mq5" >nul
    echo Copied to %%D\MQL5\Experts
    set "COPIED=1"
  )
)
if not defined COPIED (
  echo No MT5 data folder with MQL5\Experts was found. In MT5: File ^> Open Data Folder, then copy
  echo bridge\mt5\SPARKZ_Desk.mq5 into MQL5\Experts yourself.
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0bridge\mt5\save_desk_token.ps1" -EnvFile "%~dp0.env"

echo.
echo Next, in MT5 (once):
echo   1. Press F4 (MetaEditor), open Experts\SPARKZ_Desk.mq5 and press F7 (Compile). Close MetaEditor.
echo   2. Tools ^> Options ^> Expert Advisors: tick "Allow WebRequest for listed URL" and add http://127.0.0.1:8010
echo   3. In the Navigator, drag Expert Advisors ^> SPARKZ_Desk onto each chart you want analysed.
echo SPARKZ must be running (START_SPARKZ.bat). The lines update every minute.
:end
echo.
pause
