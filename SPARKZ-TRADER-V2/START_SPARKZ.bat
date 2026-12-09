@echo off
rem SPARKZ TRADER V2 - one-click start: the server (window 1), the MT5 bridge (window 2) and the dashboard.
rem Settings come from .env (made by SETUP_SPARKZ.bat on the first run). Keep MT5 open and logged in.
setlocal
cd /d "%~dp0"
title SPARKZ launcher
rem only .env counts: a SPARKZ setting left in Windows (or in this window) would override it
for %%V in (SPARKZ_PRESET MARKET_DATA_PROVIDER EXECUTION_MODE SPARKZ_BRIDGE_TOKEN TELEGRAM_BOT_TOKEN TELEGRAM_CHAT_ID BRIDGE_SYMBOL BRIDGE_WATCH BRIDGE_SERVER BRIDGE_TRADE APPROVAL_RISK) do set "%%V="

if exist ".env" (
  findstr /R /C:"^SPARKZ_PRESET=" ".env" >nul
  if not errorlevel 1 (
    powershell -NoProfile -Command "$p = ((Get-Content .env | Where-Object { $_ -match '^SPARKZ_PRESET=' } | Select-Object -First 1) -replace '^SPARKZ_PRESET=','').Trim().Trim([char]34).Trim([char]39); if (Test-Path ('config\presets\' + $p + '.yaml')) { exit 0 } else { Write-Host ('Your .env says SPARKZ_PRESET=' + $p + ', which is not a robot. Answer the robot question with assistant_daily.') -ForegroundColor Yellow; exit 1 }"
    if errorlevel 1 (
      powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_sparkz.ps1"
      if errorlevel 1 goto :fail
    )
  )
)

where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found. Install Python 3.11 and tick "Add python.exe to PATH".
  goto :fail
)

if not exist ".env" (
  echo First start: a few questions to save your settings.
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_sparkz.ps1"
  if errorlevel 1 goto :fail
)

rem install the Python packages again when backend\requirements.txt changed (a new version needs a new package)
set "SPARKZ_REQ="
for /f "usebackq delims=" %%H in (`powershell -NoProfile -Command "(Get-FileHash backend\requirements.txt -Algorithm SHA256).Hash"`) do set "SPARKZ_REQ=%%H"
set "SPARKZ_REQ_OLD="
if exist "backend\.sparkz-requirements" set /p SPARKZ_REQ_OLD=<"backend\.sparkz-requirements"
if not "%SPARKZ_REQ%"=="%SPARKZ_REQ_OLD%" (
  echo Installing the Python packages for this version ...
  python -m pip install -q -r backend\requirements.txt
  if not errorlevel 1 (
    if defined SPARKZ_REQ > "backend\.sparkz-requirements" echo %SPARKZ_REQ%
  ) else (
    echo Some Python packages could not be installed: read the messages above. SPARKZ starts anyway.
  )
)

rem build the dashboard when it is missing or its source changed (a new download): a fingerprint of
rem frontend\src, frontend\public, package.json, index.html, mobile.html and vite.config.ts is kept in frontend\dist\.sparkz-build
set "SPARKZ_FP="
for /f "usebackq delims=" %%H in (`powershell -NoProfile -Command "$f = @(Get-ChildItem frontend\src, frontend\public -Recurse -File | Sort-Object FullName) + @(Get-Item frontend\package.json, frontend\index.html, frontend\mobile.html, frontend\vite.config.ts); $s = ($f | ForEach-Object { $_.FullName.Substring((Get-Location).Path.Length) + ':' + (Get-FileHash $_.FullName -Algorithm SHA256).Hash }) -join ';'; $b = [Text.Encoding]::UTF8.GetBytes($s); ([BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($b))).Replace('-', '')"`) do set "SPARKZ_FP=%%H"
set "SPARKZ_OLD="
if exist "frontend\dist\.sparkz-build" set /p SPARKZ_OLD=<"frontend\dist\.sparkz-build"
set "SPARKZ_BUILD="
if not exist "frontend\dist\index.html" set "SPARKZ_BUILD=1"
if not exist "frontend\dist\mobile.html" set "SPARKZ_BUILD=1"
if not "%SPARKZ_FP%"=="%SPARKZ_OLD%" set "SPARKZ_BUILD=1"
if defined SPARKZ_BUILD (
  echo Building the dashboard for this version, this takes a minute ...
  set "SPARKZ_BUILD_FAILED="
  pushd frontend
  call npm install
  call npm run build
  if errorlevel 1 set "SPARKZ_BUILD_FAILED=1"
  popd
  if defined SPARKZ_BUILD_FAILED (
    echo The dashboard build failed: read the messages above. SPARKZ starts with the previous dashboard.
  ) else (
    if defined SPARKZ_FP > "frontend\dist\.sparkz-build" echo %SPARKZ_FP%
  )
)

rem a server that is already running may be an older copy (another folder, or code from before the last
rem git pull): stop it, so the server always runs the code in this folder
powershell -NoProfile -Command "$p = Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*app.main:app --port 8010*' }; if ($p) { Write-Host 'Restarting the SPARKZ server so it runs this version ...'; $p | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; Start-Sleep 2 }"
taskkill /FI "WINDOWTITLE eq SPARKZ 1 - server*" /T /F >nul 2>nul
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8010/api/bridge/status -TimeoutSec 2 | Out-Null; exit 0 } catch { exit 1 }"
if not errorlevel 1 (
  echo Another program is still answering on port 8010 and could not be stopped. Restart Windows, then START_SPARKZ.bat.
  goto :fail
) else (
  start "SPARKZ 1 - server" /D "%~dp0backend" cmd /k python -m uvicorn app.main:app --port 8010
  echo Starting the server ...
  powershell -NoProfile -Command "for ($i = 0; $i -lt 90; $i++) { try { Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8010/api/bridge/status -TimeoutSec 2 | Out-Null; exit 0 } catch { Start-Sleep 1 } }; exit 1"
  if errorlevel 1 (
    echo The server did not start: read the error in the "SPARKZ 1 - server" window.
    goto :fail
  )
)

rem the bridge is restarted too, so it runs this version (open trades stay in MT5 with their stop loss)
powershell -NoProfile -Command "$p = Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*mt5_bridge.py*' }; if ($p) { Write-Host 'Restarting the MT5 bridge so it runs this version ...'; $p | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; Start-Sleep 1 }"
taskkill /FI "WINDOWTITLE eq SPARKZ 2 - MT5 bridge*" /T /F >nul 2>nul
start "SPARKZ 2 - MT5 bridge" /D "%~dp0" cmd /k python bridge\mt5_bridge.py

findstr /R /I /C:"^PHONE_ACCESS=on" ".env" >nul 2>nul
if not errorlevel 1 (
  powershell -NoProfile -Command "if (Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*phone_access.py*' }) { exit 0 } else { exit 1 }"
  if errorlevel 1 start "SPARKZ 3 - phone access" /D "%~dp0" cmd /k python phone\phone_access.py
)

start "" http://127.0.0.1:8010
echo.
for /f "usebackq delims=" %%C in (`git rev-parse --short HEAD 2^>nul`) do echo Running version %%C from %~dp0 - the dashboard shows the same version at the bottom left
echo SPARKZ is running. Keep MT5 and the two SPARKZ windows open.
echo STOP_SPARKZ.bat closes them. SETUP_SPARKZ.bat changes the settings.
timeout /t 10 >nul
exit /b 0

:fail
echo.
pause
exit /b 1
