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
set "SRC=%~dp0bridge\mt5\SPARKZ_Desk.mq5"
if not exist "%SRC%" (
  echo SPARKZ_Desk.mq5 is not in bridge\mt5: this copy of SPARKZ is older than the analysis desk.
  echo Run "git pull" in this folder, then run INSTALL_MT5_DESK.bat again.
  goto :end
)

set "COPIED="
rem an MT5 data folder given by hand (portable MT5, or an MT5 not listed below):
rem   INSTALL_MT5_DESK.bat "the folder that File, Open Data Folder shows in MT5"
if not "%~1"=="" (
  if exist "%~1\MQL5\Experts" (
    call :copyto "%~1"
  ) else (
    echo "%~1" has no MQL5\Experts folder. In MT5 use File ^> Open Data Folder and give that folder.
  )
)

set "MQ=%APPDATA%\MetaQuotes\Terminal"
if exist "%MQ%" (
  for /d %%D in ("%MQ%\*") do (
    if exist "%%D\MQL5\Experts" call :copyto "%%D"
  )
)
if not defined COPIED (
  echo SPARKZ_Desk was NOT installed: no MT5 data folder was found.
  echo In MT5: File ^> Open Data Folder, open MQL5\Experts, and copy this file into it:
  echo   %SRC%
  echo Or run: INSTALL_MT5_DESK.bat "the data folder MT5 opened"
  goto :end
)
echo.
echo If your MT5 is not in the list above, it keeps its files elsewhere: in MT5 use File ^> Open Data Folder and run
echo   INSTALL_MT5_DESK.bat "that folder"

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
exit /b

:copyto
copy /Y "%SRC%" "%~1\MQL5\Experts\SPARKZ_Desk.mq5" >nul 2>nul
if exist "%~1\MQL5\Experts\SPARKZ_Desk.mq5" (
  fc /b "%SRC%" "%~1\MQL5\Experts\SPARKZ_Desk.mq5" >nul 2>nul
  if not errorlevel 1 (
    echo Installed in %~1\MQL5\Experts
    if exist "%~1\origin.txt" (
      for /f "usebackq delims=" %%O in (`type "%~1\origin.txt"`) do echo   ^(this is the MT5 at %%O^)
    )
    set "COPIED=1"
    exit /b
  )
)
echo Could NOT copy into %~1\MQL5\Experts ^(is MetaEditor holding the file open? close it and run this again^)
exit /b
