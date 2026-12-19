@echo off
rem SPARKZ TRADER V2 - give SPARKZ a permanent web address (e.g. https://sparkz.yourdomain.com), once.
rem Needs: a domain on a free Cloudflare account, and a dashboard password (SETUP_SPARKZ.bat).
rem Details: docs\FIXED_ADDRESS.md. Safe to run again.
setlocal
cd /d "%~dp0"
title SPARKZ - fixed web address
where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found. Install Python 3.11 and tick "Add python.exe to PATH".
  goto :end
)
if not exist ".env" (
  echo No .env yet: run SETUP_SPARKZ.bat once first.
  goto :end
)
python phone\fixed_address.py
:end
echo.
pause
