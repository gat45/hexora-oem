param(
    [Parameter(Mandatory=$true)][string]$CmdArgs,
    [Parameter(Mandatory=$true)][string]$LogPath,
    [Parameter(Mandatory=$true)][string]$DonePath,
    [string]$WorkDir = "I:\hexora\hexora-hx54",
    [string]$Python = "C:\Users\videl\AppData\Local\Programs\Python\Python312\python.exe"
)
# Lance une commande Python détachée (fenêtre cachée), sans timeout de l'outil.
# Écrit stdout/stderr dans LogPath et le code de sortie dans DonePath.
$tmpDir = Join-Path $WorkDir ".tmp"
New-Item -ItemType Directory -Force -Path $tmpDir | Out-Null
$launcher = Join-Path $tmpDir ("hxbg-" + [guid]::NewGuid().ToString("N") + ".cmd")
$body = @"
@echo off
cd /d "$WorkDir"
set TEMP=$tmpDir
set TMP=$tmpDir
"$Python" -B -u -X utf8 $CmdArgs > "$LogPath" 2>&1
echo DONE exit=%ERRORLEVEL% > "$DonePath"
"@
Set-Content -Path $launcher -Value $body -Encoding ascii
$p = Start-Process -FilePath "cmd.exe" -ArgumentList "/c", $launcher -WindowStyle Hidden -PassThru
[pscustomobject]@{ Pid = $p.Id; Log = $LogPath; Done = $DonePath; Launcher = $launcher }
