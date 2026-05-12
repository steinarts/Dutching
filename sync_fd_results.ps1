# sync_fd_results.ps1
# Kjøres 12:00 og 18:00 via Task Scheduler.
# Henter ferdigspilte kamper fra FD/API-Sports og
# kobler NT-events til FD-kamper for de siste 7 dagene.

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding           = [System.Text.Encoding]::UTF8

$TOKEN            = "eb5c75d83acb451db6bc097973908201"
$API_SPORTS_TOKEN = "9c04dfafee316ef848ecca69f13f207c"
$ROOT             = "C:\projects\repos\dutching"
$DB               = "$ROOT\dutching.db"
$DATE_STR         = (Get-Date).ToString("yyyy-MM-dd")
$DATE_FROM        = (Get-Date).AddDays(-7).ToString("yyyy-MM-dd")
$LOG              = "$ROOT\logs\sync_fd_$DATE_STR.log"

$COMPETITIONS = @(
    "PL","SA","FL1","BL1","PD","ELC","PPL","CL","EC",
    "BL2","EL1","EL2","NES","EL","ECL","ENL","DED","EED","BPL","DSL","TSL","SWE","BRA","ARG","MLS","SPD2","IB2",
    "SPL","SAPL"
)

function Log($msg) {
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    $line = "$ts  $msg"
    Write-Host $line
    Add-Content -Path $LOG -Value $line -Encoding UTF8
}

Log "=== sync_fd_results START ($DATE_FROM .. $DATE_STR) ==="

$env:FOOTBALL_DATA_TOKEN = $TOKEN
$env:API_SPORTS_TOKEN    = $API_SPORTS_TOKEN

# 1. Sync FD/API-Sports-resultater (siste 7 dager)
Log "--- Step 1: sync_results ---"
& "$ROOT\venv\Scripts\python.exe" "$ROOT\scripts\sync_results.py" `
    --competition $COMPETITIONS `
    --date-from $DATE_FROM `
    --date-to   $DATE_STR `
    --db        $DB `
    2>&1 | ForEach-Object { Log ([string]$_) }
if ($LASTEXITCODE -ne 0) {
    Log "WARNING sync_results exited with code $LASTEXITCODE - continuing"
}

# 2. Koble NT-events til FD-kamper
Log "--- Step 2: link_events ---"
& "$ROOT\venv\Scripts\python.exe" "$ROOT\scripts\link_events.py" `
    --date-from $DATE_FROM `
    --date-to   $DATE_STR `
    --db        $DB `
    2>&1 | ForEach-Object { Log ([string]$_) }
if ($LASTEXITCODE -ne 0) {
    Log "WARNING link_events exited with code $LASTEXITCODE - continuing"
}

Log "=== sync_fd_results DONE ==="
