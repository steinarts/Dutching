# sync_results_daily.ps1
# Kjøres daglig av DutchingSyncResults NT-task.
# Henter kampresultater for de siste 7 og neste 7 dagene fra football-data.org,
# og lenker NT-events mot FD-kamper etterpå.

Set-Location C:\projects\repos\dutching

$python    = "C:\projects\repos\dutching\venv\Scripts\python.exe"
$db        = "C:\projects\repos\dutching\dutching.db"
$dateFrom  = (Get-Date).AddDays(-7).ToString("yyyy-MM-dd")
$dateTo    = (Get-Date).AddDays(7).ToString("yyyy-MM-dd")

$env:FOOTBALL_DATA_TOKEN = "eb5c75d83acb451db6bc097973908201"

$competitions = "PL", "SA", "FL1", "BL1", "PD", "ELC", "ENL", "DED", "BL2", "EED", "EL1", "EL2", "PPL", "NES", "CL", "EL"

Write-Host "[$(Get-Date -Format 'HH:mm:ss')] FD sync: $dateFrom -> $dateTo"

& $python scripts\sync_results.py `
    --competition @competitions `
    --date-from $dateFrom `
    --date-to   $dateTo `
    --db        $db

if ($LASTEXITCODE -eq 0) {
    Write-Host "[$(Get-Date -Format 'HH:mm:ss')] sync_results OK — kjører link_events"
    & $python scripts\link_events.py --db $db
    Write-Host "[$(Get-Date -Format 'HH:mm:ss')] link_events ferdig (exit $LASTEXITCODE)"
} else {
    Write-Host "[$(Get-Date -Format 'HH:mm:ss')] sync_results feiler (exit $LASTEXITCODE)" -ForegroundColor Red
}
