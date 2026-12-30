$ErrorActionPreference = 'Continue'
$adb = if (Test-Path 'C:\Program Files\platform-tools\adb.exe') { 'C:\Program Files\platform-tools\adb.exe' } else { 'adb' }
# Redirige les ports des moteurs du telephone vers ce PC (Qwen4 clone 8080, OP15 HTP 8899).
& $adb forward tcp:8080 tcp:8080 2>$null | Out-Null
& $adb forward tcp:8899 tcp:8899 2>$null | Out-Null
& $adb forward tcp:8766 tcp:8766 2>$null | Out-Null
& $adb forward tcp:8790 tcp:8790 2>$null | Out-Null
$env:ADB = $adb
Set-Location (Join-Path $PSScriptRoot 'backend')
node src/server.mjs
