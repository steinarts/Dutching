# backup_db.ps1
# Kjøres daglig via NT-task kl 09:00
# Registrer med: schtasks /Create /TN "DutchingBackup" /TR "powershell -NonInteractive -WindowStyle Hidden -File C:\projects\repos\dutching\backup_db.ps1" /SC DAILY /ST 09:00 /RL HIGHEST /F

$nasPath   = "\\192.168.1.102\dutching-backup"
$nasUser   = "backup-user"    # <-- bytt ut
$nasPass   = "Eta_Backup"       # <-- bytt ut
$sourceDb  = "C:\projects\repos\dutching\dutching.db"
$sourcePoi = "C:\projects\repos\dutching\poisson_fits.db"
$logFile   = "C:\projects\repos\dutching\logs\backup.log"
$keepDays  = 14

$date = Get-Date -Format "yyyyMMdd_HHmm"

function Write-Log($msg) {
    $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    "$ts  $msg" | Tee-Object -FilePath $logFile -Append
}

net use $nasPath /user:$nasUser $nasPass /persistent:no 2>&1 | Out-Null

if (-not (Test-Path $nasPath)) {
    Write-Log "FEIL: Kan ikke nå NAS $nasPath"
    exit 1
}

try {
    Copy-Item $sourceDb "$nasPath\dutching_$date.db" -Force
    Write-Log "OK  dutching.db -> dutching_$date.db"
} catch { Write-Log "FEIL dutching.db: $_" }

try {
    Copy-Item $sourcePoi "$nasPath\poisson_fits_$date.db" -Force
    Write-Log "OK  poisson_fits.db -> poisson_fits_$date.db"
} catch { Write-Log "FEIL poisson_fits.db: $_" }

Get-ChildItem "$nasPath\*.db" |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$keepDays) } |
    ForEach-Object { Remove-Item $_.FullName; Write-Log "SLETTET $($_.Name)" }

net use $nasPath /delete 2>&1 | Out-Null
Write-Log "Backup fullfort."