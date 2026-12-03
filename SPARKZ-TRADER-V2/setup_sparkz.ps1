# SPARKZ TRADER V2 - one-time setup (run SETUP_SPARKZ.bat; run it again any time to change something).
# Saves your settings in SPARKZ-TRADER-V2\.env on THIS computer only. That file is in .gitignore: it is never
# uploaded. The server and the MT5 bridge both read it, so you never type passwords into the windows again.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$envFile = Join-Path $root ".env"

$old = [ordered]@{}
if (Test-Path $envFile) {
    foreach ($line in Get-Content $envFile) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
            $v = $Matches[2].Trim()
            if ($v.Length -ge 2 -and (($v.StartsWith('"') -and $v.EndsWith('"')) -or ($v.StartsWith("'") -and $v.EndsWith("'")))) {
                $v = $v.Substring(1, $v.Length - 2)
            } else { $v = ($v -split ' #')[0].Trim() }
            $old[$Matches[1]] = $v
        }
    }
}

function Ask([string]$label, [string]$key, [string]$default, [switch]$Secret) {
    $cur = if ($old.Contains($key) -and $old[$key]) { $old[$key] } else { $default }
    if ($Secret) {
        $hint = if ($cur) { "Enter = keep the saved one" } else { "Enter = skip" }
        $sec = Read-Host -AsSecureString "$label ($hint)"
        $v = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
    } else {
        $v = Read-Host "$label [$cur]"
    }
    if ([string]::IsNullOrWhiteSpace($v)) { $v = $cur }
    return "$v".Trim()
}

Write-Host ""
Write-Host "SPARKZ TRADER V2 setup" -ForegroundColor Red
Write-Host "Press Enter to keep the value shown in [brackets]."
Write-Host ""

Write-Host "Where should the robot's orders go?"
Write-Host "  1 = your MT5 DEMO account (recommended)"
Write-Host "  2 = paper simulation only (MT5 prices, no orders in MT5)"
$curMode = if ($old["EXECUTION_MODE"] -eq "SIMULATION") { "2" } else { "1" }
$m = Ask "Choose 1 or 2" "_MODE" $curMode
$mode = if ($m -eq "2") { "SIMULATION" } else { "MT5_DEMO" }
if ($old["EXECUTION_MODE"] -eq "MT5_LIVE") {
    Write-Host "Your .env says MT5_LIVE (real account). Keep it? y/n" -ForegroundColor Yellow
    if ((Read-Host) -match '^[yY]') { $mode = "MT5_LIVE" }
}

Write-Host ""
Write-Host "RECOMMENDED SETUP (the only robots that held up in the 2008-2026 tests, see the README):" -ForegroundColor Green
Write-Host "  the daily gold robot + the daily BTC and ETH robots (automatic), 0.5% risk per trade (never above 1%),"
Write-Host "  3% total risk, the scalper OFF. No strategy is guaranteed: expect losing trades, months and some losing years."
$curRec = "y"
$rec = Ask "Use the recommended setup? y/n" "_RECOMMENDED" $curRec
if ($rec -match '^[yY]') {
    $sfx = ""
    $g = if ($old["BRIDGE_SYMBOL"]) { $old["BRIDGE_SYMBOL"] } else { "XAUUSDm" }
    if ($g.ToUpper().StartsWith("XAUUSD")) { $sfx = $g.Substring(6) }
    $w = @()
    if ($old["BRIDGE_WATCH"]) { $w = @($old["BRIDGE_WATCH"].Split(",") | Where-Object { $_ }) }
    foreach ($c in @("BTCUSD" + $sfx, "ETHUSD" + $sfx)) { if ($w -notcontains $c) { $w += $c } }
    $old["BRIDGE_WATCH"] = ($w -join ",")
    $old["SPARKZ_PRESET"] = "assistant_daily"
    $old["RISK_PERCENT"] = "0.5"; $old["MAX_RISK_PERCENT"] = "1"; $old["TOTAL_RISK_PERCENT"] = "3"
    $old["APPROVAL_TF"] = "1d"; $old["APPROVAL_AUTO_MARKETS"] = "BTCUSD,ETHUSD"; $old["APPROVAL_DEFAULT_MODE"] = "off"
    $old["APPROVAL_RISK_PERCENT"] = "0.5"; $old["SCALPER"] = "off"
    Write-Host "Recommended values filled in below: press Enter to keep them." -ForegroundColor Green
}
$presets = @(Get-ChildItem (Join-Path $root "config\presets") -Filter *.yaml | ForEach-Object { $_.BaseName })
if ($old["SPARKZ_PRESET"] -and $presets -notcontains $old["SPARKZ_PRESET"]) { $old.Remove("SPARKZ_PRESET") }
while ($true) {
    $preset = Ask "Robot name (assistant_daily = the daily gold robot)" "SPARKZ_PRESET" "assistant_daily"
    if ($presets -contains $preset) { break }
    Write-Host ("'" + $preset + "' is not a robot name. Type one of: " + ($presets -join ", ")) -ForegroundColor Yellow
}
$symbol = Ask "Gold's name in your MT5 Market Watch" "BRIDGE_SYMBOL" "XAUUSDm"
Write-Host "Markets for the chart and for trade proposals, as named in MT5's Market Watch, e.g."
Write-Host "  forex EURUSDm,GBPUSDm,USDJPYm  crypto BTCUSDm,ETHUSDm  indices USTECm,US30m  oil USOILm  stocks AAPLm"
$watch = Ask "Markets (comma separated, no spaces)" "BRIDGE_WATCH" "EURUSDm,GBPUSDm,USDJPYm"
$risk = Ask "Risk per trade you approve, in your account currency (lost if the stop loss is hit)" "APPROVAL_RISK" "10"
$total = Ask "Total risk limit: the most all open trades together may lose at their stop losses, in % of equity" "TOTAL_RISK_PERCENT" "3"
Write-Host "Gold robot lot size: from your CURRENT equity, so a stop loss costs about RISK_PERCENT of it (0.01 lot = 1 per 1 dollar of gold)."
Write-Host "If even 0.01 lot would lose more than MAX_RISK_PERCENT at the stop, the trade is skipped. The daily robot's stops are often"
Write-Host "about 200 dollars away now: 0.01 lot then risks about 200, i.e. 2 percent of 10,000 (the robot trades only if MAX_RISK_PERCENT allows it)."
while ($true) {
    $riskPct = Ask "Risk per gold robot trade, in % of equity" "RISK_PERCENT" "0.25"
    $maxPct = Ask "Never risk more than this % of equity on one trade (otherwise the trade is skipped)" "MAX_RISK_PERCENT" "0.5"
    $rp = 0.0; $mp = 0.0
    $okR = [double]::TryParse($riskPct, [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$rp)
    $okM = [double]::TryParse($maxPct, [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$mp)
    if ($okR -and $okM -and $rp -gt 0 -and $rp -le 5 -and $mp -gt 0 -and $mp -le 10 -and $rp -le $mp) { break }
    Write-Host "Use numbers like 0.25 and 0.5 (with a dot): risk between 0 and 5, maximum between 0 and 10, risk not above the maximum." -ForegroundColor Yellow
    $old.Remove("RISK_PERCENT"); $old.Remove("MAX_RISK_PERCENT")
}
$mt5path = Ask "Full path of MT5's terminal64.exe, so SPARKZ can open MT5 itself (Enter = you open MT5)" "BRIDGE_MT5_PATH" ""
$curPhone = if ($old["PHONE_ACCESS"] -eq "on") { "y" } else { "n" }
$phone = Ask "Open the dashboard on your phone from anywhere (free Cloudflare link sent to Telegram)? y/n" "_PHONE" $curPhone
$dashPw = ""
$dashHash = $old["SPARKZ_DASHBOARD_PASSWORD_HASH"]
if ($phone -match '^[yY]') {
    while ($true) {
        $dashPw = Ask "Dashboard password for the phone (at least 10 characters; Enter = keep the saved one)" "SPARKZ_DASHBOARD_PASSWORD" "" -Secret
        if ($dashPw.Length -ge 10) { break }
        if (-not $dashPw -and $dashHash) { break }
        Write-Host "At least 10 characters, please." -ForegroundColor Yellow
    }
}
# the password is never written to .env: only its PBKDF2-SHA256 hash (the server checks against it)
function HashPw([string]$pw) {
    $salt = New-Object byte[] 16
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($salt)
    $kdf = New-Object Security.Cryptography.Rfc2898DeriveBytes($pw, $salt, 200000, [Security.Cryptography.HashAlgorithmName]::SHA256)
    return "pbkdf2_sha256`$200000`$" + [Convert]::ToBase64String($salt) + "`$" + [Convert]::ToBase64String($kdf.GetBytes(32))
}
if ($dashPw) { $dashHash = HashPw $dashPw }
$curLive = if ($old["LIVE_SWITCH"] -eq "armed") { "y" } else { "n" }
Write-Host "Real money from the phone: the phone app can switch SPARKZ to your REAL MT5 account only if you allow it here AND confirm in window 2 at every start." -ForegroundColor Yellow
$live = Ask "Allow switching to REAL money from the phone? y/n" "_LIVE" $curLive
$tgToken = Ask "Telegram bot token from @BotFather" "TELEGRAM_BOT_TOKEN" "" -Secret
$tgChat = Ask "Telegram chat id (a number; Enter = skip)" "TELEGRAM_CHAT_ID" ""

# the server and the bridge read the same file, so the bridge password can simply be a long random one
$token = $old["SPARKZ_BRIDGE_TOKEN"]
if (-not $token) {
    $bytes = New-Object byte[] 24
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $token = ([Convert]::ToBase64String($bytes)).Replace('+', 'A').Replace('/', 'B').Replace('=', '')
}

function Q([string]$v) { if ($v.Contains('"')) { return "'" + $v + "'" } return '"' + $v + '"' }
$managed = @("MARKET_DATA_PROVIDER", "EXECUTION_MODE", "SPARKZ_PRESET", "SPARKZ_BRIDGE_TOKEN", "TELEGRAM_BOT_TOKEN",
             "TELEGRAM_CHAT_ID", "BRIDGE_SYMBOL", "BRIDGE_WATCH", "BRIDGE_SERVER", "BRIDGE_TRADE", "_MODE",
             "APPROVAL_RISK", "TOTAL_RISK_PERCENT", "RISK_PERCENT", "MAX_RISK_PERCENT", "BRIDGE_MT5_PATH", "PHONE_ACCESS", "SPARKZ_DASHBOARD_PASSWORD", "SPARKZ_DASHBOARD_PASSWORD_HASH", "_PHONE", "LIVE_SWITCH", "_LIVE", "_RECOMMENDED")
$lines = @(
    "# SPARKZ TRADER V2 settings, written by setup_sparkz.ps1. Private: never share or upload this file.",
    "MARKET_DATA_PROVIDER=BRIDGE",
    "EXECUTION_MODE=$mode",
    "SPARKZ_PRESET=$preset",
    "SPARKZ_BRIDGE_TOKEN=$(Q $token)",
    "BRIDGE_SYMBOL=$symbol",
    "BRIDGE_WATCH=$watch",
    "BRIDGE_SERVER=http://127.0.0.1:8010",
    "BRIDGE_TRADE=$(if ($mode -eq 'SIMULATION') { 'false' } else { 'true' })",
    "APPROVAL_RISK=$risk",
    "TOTAL_RISK_PERCENT=$total",
    "RISK_PERCENT=$riskPct",
    "MAX_RISK_PERCENT=$maxPct"
)
if ($mt5path) { $lines += "BRIDGE_MT5_PATH=" + (Q $mt5path.Trim([char]34)) }
if (($phone -match '^[yY]') -and $dashHash) { $lines += "PHONE_ACCESS=on"; $lines += "SPARKZ_DASHBOARD_PASSWORD_HASH=$(Q $dashHash)" } else { $lines += "PHONE_ACCESS=off" }
if ($live -match '^[yY]') { $lines += "LIVE_SWITCH=armed" } else { $lines += "LIVE_SWITCH=off" }
if ($tgToken) { $lines += "TELEGRAM_BOT_TOKEN=$(Q $tgToken)" }
if ($tgChat) { $lines += "TELEGRAM_CHAT_ID=$(Q $tgChat)" }
foreach ($k in $old.Keys) {                       # anything else you added by hand stays
    if ($managed -notcontains $k) { $lines += "$k=$(Q $old[$k])" }
}
[IO.File]::WriteAllText($envFile, ($lines -join "`r`n") + "`r`n", (New-Object Text.UTF8Encoding $false))

Write-Host ""
Write-Host "Saved to $envFile" -ForegroundColor Green
Write-Host ("Orders: " + $mode + " | robot: " + $preset + " | gold: " + $symbol + " | markets: " + $watch + " | risk per approved trade: " + $risk)
Write-Host ("Telegram: " + $(if ($tgToken -and $tgChat) { "on" } else { "off" }))
Write-Host "Start SPARKZ with START_SPARKZ.bat"
