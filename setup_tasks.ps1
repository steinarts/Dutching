# setup_tasks.ps1
# Kjøre én gang i PowerShell (som administrator) for å registrere
# de to planlagte oppgavene i Windows Task Scheduler.
#
# Bruk:
#   Right-click PowerShell -> "Run as Administrator"
#   cd C:\projects\repos\dutching
#   .\setup_tasks.ps1

$ROOT = "C:\projects\repos\dutching"

# ── Morgenoppgave: analyze_day (08:00 hver dag) ───────────────────────────────
$action  = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-WindowStyle Hidden -NonInteractive -ExecutionPolicy Bypass -File `"$ROOT\analyze_day.ps1`""

$trigger = New-ScheduledTaskTrigger -Daily -At "08:00"

$settings = New-ScheduledTaskSettingsSet `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1) `
    -StartWhenAvailable

Register-ScheduledTask `
    -TaskName   "DutchingAnalyze" `
    -Action     $action `
    -Trigger    $trigger `
    -Settings   $settings `
    -RunLevel   Highest `
    -Force

Write-Host "OK  DutchingAnalyze -> 08:00 daglig"

# ── Kveldsoppgave: sync_backtest (23:30 hver dag) ────────────────────────────
$action2  = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-WindowStyle Hidden -NonInteractive -ExecutionPolicy Bypass -File `"$ROOT\sync_backtest.ps1`""

$trigger2 = New-ScheduledTaskTrigger -Daily -At "23:30"

Register-ScheduledTask `
    -TaskName   "DutchingSync" `
    -Action     $action2 `
    -Trigger    $trigger2 `
    -Settings   $settings `
    -RunLevel   Highest `
    -Force

Write-Host "OK  DutchingSync    -> 23:30 daglig"

# ── Dagtid: sync_fd_results (12:00 og 18:00 hver dag) ────────────────────────
$action3  = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-WindowStyle Hidden -NonInteractive -ExecutionPolicy Bypass -File `"$ROOT\sync_fd_results.ps1`""

$trigger3a = New-ScheduledTaskTrigger -Daily -At "12:00"
$trigger3b = New-ScheduledTaskTrigger -Daily -At "18:00"

Register-ScheduledTask `
    -TaskName   "DutchingSyncFD_Noon" `
    -Action     $action3 `
    -Trigger    $trigger3a `
    -Settings   $settings `
    -RunLevel   Highest `
    -Force

Register-ScheduledTask `
    -TaskName   "DutchingSyncFD_Evening" `
    -Action     $action3 `
    -Trigger    $trigger3b `
    -Settings   $settings `
    -RunLevel   Highest `
    -Force

Write-Host "OK  DutchingSyncFD_Noon    -> 12:00 daglig"
Write-Host "OK  DutchingSyncFD_Evening -> 18:00 daglig"

Write-Host ""
Write-Host "Verifiser med: Get-ScheduledTask | Where-Object TaskName -like 'Dutching*'"
