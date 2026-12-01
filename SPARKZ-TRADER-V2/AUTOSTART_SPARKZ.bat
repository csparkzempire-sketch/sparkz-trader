@echo off
rem SPARKZ TRADER V2 - start SPARKZ automatically when Windows starts (for a VPS or an always-on PC).
rem Double-click once to turn it ON, again to turn it OFF. It adds / removes a shortcut to START_SPARKZ.bat in your
rem Startup folder. Windows must log you in after a reboot (see VPS_GUIDE.md, "Log in automatically").
setlocal
set "LNK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\SPARKZ.lnk"
if exist "%LNK%" (
  del "%LNK%"
  echo Auto-start is now OFF: SPARKZ no longer starts with Windows.
) else (
  powershell -NoProfile -Command "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:APPDATA + '\Microsoft\Windows\Start Menu\Programs\Startup\SPARKZ.lnk'); $s.TargetPath = '%~dp0START_SPARKZ.bat'; $s.WorkingDirectory = '%~dp0'; $s.Save()"
  if exist "%LNK%" (
    echo Auto-start is now ON: SPARKZ starts by itself each time Windows starts.
    echo Set BRIDGE_MT5_PATH in SETUP_SPARKZ.bat so MT5 opens by itself too.
  ) else (
    echo Could not create the shortcut.
  )
)
echo.
pause
