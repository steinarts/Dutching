# sync_nt_live.ps1
# Kjoeres hvert 30. minutt mellom 17:00 og 01:00 via Task Scheduler.
# Henter score direkte fra NT livedata API for kamper som er ferdig.
# NT API holder data i ca 5 timer etter kampslutt, saa vi maa innhente
# innenfor det vinduet.

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding           = [System.Text.Encoding]::UTF8

$ROOT = "C:\projects\repos\dutching"
$DB   = "$ROOT\dutching.db"
$DATE_STR = (Get-Date).ToString("yyyy-MM-dd")
$LOG  = "$ROOT\logs\nt_live_$DATE_STR.log"

function Log($msg) {
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    $line = "$ts  $msg"
    Write-Host $line
    Add-Content -Path $LOG -Value $line -Encoding UTF8
}

Log "--- sync_nt_live START ---"

& python "$ROOT\scripts\sync_nt_results.py" `
    --lookback-hours 24 `
    --db             $DB `
    2>&1 | ForEach-Object { Log ([string]$_) }

if ($LASTEXITCODE -ne 0) {
    Log "WARNING sync_nt_results exited with code $LASTEXITCODE"
} else {
    Log "--- sync_nt_live DONE ---"
}
