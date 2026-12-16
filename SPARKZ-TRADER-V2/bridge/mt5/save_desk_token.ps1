# Saves SPARKZ_BRIDGE_TOKEN from .env into MT5's Common\Files\sparkz_desk.txt for the SPARKZ_Desk drawing tool.
# The token is never printed. Called by INSTALL_MT5_DESK.bat.
param([string]$EnvFile = ".env")
$line = Get-Content -Path $EnvFile | Where-Object { $_ -match '^\s*SPARKZ_BRIDGE_TOKEN\s*=' } | Select-Object -First 1
if (-not $line) { Write-Host "No SPARKZ_BRIDGE_TOKEN in .env: run SETUP_SPARKZ.bat first."; exit 1 }
$value = ($line -split '=', 2)[1].Trim().Trim('"').Trim("'")
if (-not $value) { Write-Host "SPARKZ_BRIDGE_TOKEN is empty in .env: run SETUP_SPARKZ.bat first."; exit 1 }
$dir = Join-Path $env:APPDATA "MetaQuotes\Terminal\Common\Files"
New-Item -ItemType Directory -Force -Path $dir | Out-Null
[IO.File]::WriteAllText((Join-Path $dir "sparkz_desk.txt"), $value)
Write-Host "Token saved for SPARKZ_Desk (not shown)."
