# Optional workstation PostgreSQL dump. Kubernetes deployments should use the
# cluster's approved PostgreSQL backup and restore system instead.

$root = "C:\projects\repos\dutching"
$logFile = Join-Path $root "logs\backup.log"
$keepDays = 14
$date = Get-Date -Format "yyyyMMdd_HHmm"

New-Item -ItemType Directory -Path (Split-Path $logFile) -Force | Out-Null

function Write-Log($message) {
    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    "$timestamp  $message" | Tee-Object -FilePath $logFile -Append
}

try {
    if (-not $env:DATABASE_URL) {
        throw "DATABASE_URL is not set."
    }
    if (-not $env:DUTCHING_BACKUP_PATH) {
        throw "DUTCHING_BACKUP_PATH is not set to an accessible backup directory."
    }
    if (-not (Test-Path $env:DUTCHING_BACKUP_PATH -PathType Container)) {
        throw "Backup directory is not accessible."
    }

    $pgDump = Get-Command pg_dump -ErrorAction Stop
    $databaseUri = [System.Uri]$env:DATABASE_URL
    $userInfo = [System.Uri]::UnescapeDataString($databaseUri.UserInfo)
    $separator = $userInfo.IndexOf(':')
    if ($separator -lt 1) {
        throw "DATABASE_URL must include a PostgreSQL username and password."
    }

    $env:PGHOST = $databaseUri.Host
    $env:PGPORT = if ($databaseUri.Port -gt 0) { "$($databaseUri.Port)" } else { "5432" }
    $env:PGUSER = $userInfo.Substring(0, $separator)
    $env:PGPASSWORD = $userInfo.Substring($separator + 1)
    $env:PGDATABASE = [System.Uri]::UnescapeDataString(
        $databaseUri.AbsolutePath.TrimStart('/')
    )

    foreach ($parameter in $databaseUri.Query.TrimStart('?').Split('&')) {
        $pair = $parameter.Split('=', 2)
        if ($pair.Count -eq 2 -and $pair[0] -eq 'sslmode') {
            $env:PGSSLMODE = [System.Uri]::UnescapeDataString($pair[1])
        }
    }

    $backupFile = Join-Path $env:DUTCHING_BACKUP_PATH "dutching_$date.dump"
    & $pgDump.Source --format=custom --no-password --file $backupFile
    if ($LASTEXITCODE -ne 0) {
        throw "pg_dump exited with code $LASTEXITCODE."
    }
    Write-Log "PostgreSQL backup created: $backupFile"

    Get-ChildItem (Join-Path $env:DUTCHING_BACKUP_PATH "dutching_*.dump") |
        Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$keepDays) } |
        ForEach-Object {
            Remove-Item $_.FullName
            Write-Log "Expired backup removed: $($_.Name)"
        }
} catch {
    Write-Log "PostgreSQL backup failed: $_"
    throw
} finally {
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
}
