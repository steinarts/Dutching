# analyze_day.ps1
# Kjøres morgen (f.eks. 08:00) via Task Scheduler.
# Henter dagens NT FBL-events, kjører dutching-analyse og lagrer til DB.

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding           = [System.Text.Encoding]::UTF8

$TOKEN    = "eb5c75d83acb451db6bc097973908201"
$ROOT     = "C:\projects\repos\dutching"
$DB       = "$ROOT\dutching.db"
$DATE_STR = (Get-Date).ToString("yyyy-MM-dd")
$LOG      = "$ROOT\logs\analyze_$DATE_STR.log"

function Log($msg) {
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    $line = "$ts  $msg"
    Write-Host $line
    Add-Content -Path $LOG -Value $line -Encoding UTF8
}

Log "=== analyze_day START (date=$DATE_STR) ==="

$env:FOOTBALL_DATA_TOKEN = $TOKEN

& python "$ROOT\main.py" --save-db $DB 2>&1 | ForEach-Object { Log ([string]$_) }

if ($LASTEXITCODE -ne 0) {
    Log "ERROR: python exited with code $LASTEXITCODE"
    exit 1
}

Log "=== analyze_day DONE ==="
