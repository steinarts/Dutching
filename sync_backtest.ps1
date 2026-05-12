# sync_backtest.ps1
# Kjøres kveld (23:30) via Task Scheduler.
# 1. Henter skår direkte fra NT livedata API (ingen auth, rask)
# 2. Henter resultater fra FD/API-Sports (fallback for kamper NT ikke lenger har data på)
# 3. Kobler NT-events til FD-kamper
# 4. Kjører backtest og skriver rapport til logg
#
# Kjør også sync_nt_results alene tidlig morgen (f.eks. 06:00) for å fange
# senkvelds-/nattlige kamper (Amerika, Asia) som er ferdig etter 23:30.

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding           = [System.Text.Encoding]::UTF8

$TOKEN           = "eb5c75d83acb451db6bc097973908201"
$API_SPORTS_TOKEN = "9c04dfafee316ef848ecca69f13f207c"
$ROOT     = "C:\projects\repos\dutching"
$DB       = "$ROOT\dutching.db"
$DATE_STR  = (Get-Date).ToString("yyyy-MM-dd")
$DATE_FROM = (Get-Date).AddDays(-7).ToString("yyyy-MM-dd")
$LOG       = "$ROOT\logs\sync_$DATE_STR.log"

# Ligaer fra football-data.org (gratis tier)
$FD_COMPETITIONS = "PL", "SA", "FL1", "BL1", "PD", "ELC", "PPL", "CL", "EC"

# Ligaer fra API-Sports (100 req/dag, ~1 req per liga per kjoring)
$AS_COMPETITIONS = "NES", "EL", "ECL", "BL2", "EL1", "EL2", "ENL", "DED", "EED", "BPL", "DSL", "TSL", "SWE", "BRA", "ARG", "MLS", "SPD2", "IB2"

$COMPETITIONS = $FD_COMPETITIONS + $AS_COMPETITIONS

function Log($msg) {
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    $line = "$ts  $msg"
    Write-Host $line
    Add-Content -Path $LOG -Value $line -Encoding UTF8
}

Log "=== sync_backtest START (date=$DATE_STR, window=$DATE_FROM..$DATE_STR) ==="

$env:FOOTBALL_DATA_TOKEN = $TOKEN
$env:API_SPORTS_TOKEN    = $API_SPORTS_TOKEN

# ── 1. NT livedata-resultater (direkte, ingen auth, dekker alle ligaer) ───────
Log "--- Step 1: sync_nt_results (siste 30 timer) ---"
& python "$ROOT\scripts\sync_nt_results.py" `
    --lookback-hours 30 `
    --db             $DB `
    2>&1 | ForEach-Object { Log ([string]$_) }
if ($LASTEXITCODE -ne 0) {
    Log "WARNING sync_nt_results exited with code $LASTEXITCODE — continuing"
}

# ── 2. Sync FD/API-Sports-resultater (fallback, siste 7 dager) ───────────────
Log "--- Step 2: sync_results ($DATE_FROM .. $DATE_STR) ---"
& python "$ROOT\scripts\sync_results.py" `
    --competition @COMPETITIONS `
    --date-from $DATE_FROM `
    --date-to   $DATE_STR `
    --db        $DB `
    2>&1 | ForEach-Object { Log ([string]$_) }
if ($LASTEXITCODE -ne 0) {
    Log "WARNING sync_results exited with code $LASTEXITCODE — continuing"
}

# ── 3. Koble NT-events til FD-kamper (siste 7 dager) ────────────────────────
Log "--- Step 3: link_events ($DATE_FROM .. $DATE_STR) ---"
& python "$ROOT\scripts\link_events.py" `
    --date-from $DATE_FROM `
    --date-to   $DATE_STR `
    --db        $DB `
    2>&1 | ForEach-Object { Log ([string]$_) }
if ($LASTEXITCODE -ne 0) {
    Log "WARNING link_events exited with code $LASTEXITCODE — continuing"
}

# ── 4. Backtest ───────────────────────────────────────────────────────────────
Log "--- Step 4: backtest ---"
& python "$ROOT\scripts\backtest.py" `
    --date    $DATE_STR `
    --db      $DB `
    --verbose `
    2>&1 | ForEach-Object { Log ([string]$_) }
if ($LASTEXITCODE -ne 0) {
    Log "ERROR backtest failed with code $LASTEXITCODE"
    exit 1
}

Log "=== sync_backtest DONE ==="

