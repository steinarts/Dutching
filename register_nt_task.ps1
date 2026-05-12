# register_nt_task.ps1 - Registrerer Task Scheduler-jobber for NT livedata sync
#
# To jobber:
#   DutchingNTLiveSync    - 07:00-01:00 hvert 30. min (Asia + Europa + helgekamper)
#   DutchingNTLiveAmerica - 01:30-06:00 hvert 30. min (Amerika/Asia som slutter på natten)

# ── Jobb 1: Asia + Europa + helger (07:00 → 01:00, 18 timer) ────────────────
Unregister-ScheduledTask -TaskName 'DutchingNTLiveSync' -TaskPath '\dutching\' -Confirm:$false -ErrorAction SilentlyContinue

$xmlEurope = @'
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>NT livedata hvert 30. min fra 07:00 til 01:00. Dekker K-League/A-League (07-12 CET), helgekamper (PL/BL fra 13:30) og europeiske kvelder.</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <Repetition>
        <Interval>PT30M</Interval>
        <Duration>PT18H</Duration>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <StartBoundary>2026-03-15T07:00:00</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT5M</ExecutionTimeLimit>
    <Enabled>true</Enabled>
    <StartWhenAvailable>true</StartWhenAvailable>
  </Settings>
  <Actions>
    <Exec>
      <Command>wscript.exe</Command>
      <Arguments>//nologo C:\projects\repos\dutching\run_hidden.vbs</Arguments>
    </Exec>
  </Actions>
</Task>
'@

Register-ScheduledTask -TaskName 'DutchingNTLiveSync' -TaskPath '\dutching\' -Xml $xmlEurope -Force | Out-Null
Write-Host "Registrert: DutchingNTLiveSync (07:00-01:00, hvert 30. min)"

# ── Jobb 2: Amerika / Asia (01:30 → 06:00, 4,5 timer) ───────────────────────
Unregister-ScheduledTask -TaskName 'DutchingNTLiveAmerica' -TaskPath '\dutching\' -Confirm:$false -ErrorAction SilentlyContinue

$xmlAmerica = @'
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>NT livedata hvert 30. min fra 01:30 til 06:00. Dekker MLS/Brasil/Argentina som slutter 01-05 CET.</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <Repetition>
        <Interval>PT30M</Interval>
        <Duration>PT4H30M</Duration>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <StartBoundary>2026-03-15T01:30:00</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT5M</ExecutionTimeLimit>
    <Enabled>true</Enabled>
    <StartWhenAvailable>true</StartWhenAvailable>
  </Settings>
  <Actions>
    <Exec>
      <Command>wscript.exe</Command>
      <Arguments>//nologo C:\projects\repos\dutching\run_hidden.vbs</Arguments>
    </Exec>
  </Actions>
</Task>
'@

Register-ScheduledTask -TaskName 'DutchingNTLiveAmerica' -TaskPath '\dutching\' -Xml $xmlAmerica -Force | Out-Null
Write-Host "Registrert: DutchingNTLiveAmerica (01:30-06:00, hvert 30. min)"

# ── Jobb 3: Dashboard web-server (starter ved boot, kjører kontinuerlig) ────
Unregister-ScheduledTask -TaskName 'DutchingDashboard' -TaskPath '\dutching\' -Confirm:$false -ErrorAction SilentlyContinue

$xmlDashboard = @'
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Dutching Flask dashboard på port 5001. Starter automatisk ved innlogging og kjører kontinuerlig.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Enabled>true</Enabled>
    <StartWhenAvailable>true</StartWhenAvailable>
  </Settings>
  <Actions>
    <Exec>
      <Command>wscript.exe</Command>
      <Arguments>//nologo C:\projects\repos\dutching\run_dashboard_hidden.vbs</Arguments>
    </Exec>
  </Actions>
</Task>
'@

Register-ScheduledTask -TaskName 'DutchingDashboard' -TaskPath '\dutching\' -Xml $xmlDashboard -Force | Out-Null
Write-Host "Registrert: DutchingDashboard (ved innlogging, http://localhost:5001)"

# ── Jobb 4: Daglig FD-resultsynk (07:15 hver dag) ───────────────────────────
# Henter kampresultater fra football-data.org for siste 7 + neste 7 dager.
# Oppdaterer fd_matches og kjører link_events automatisk etterpå.
Unregister-ScheduledTask -TaskName 'DutchingSyncResults' -TaskPath '\dutching\' -Confirm:$false -ErrorAction SilentlyContinue

$xmlSyncResults = @'
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Daglig synk av FD-kampresultater kl. 07:15. Dekker 7 dager bakover og 7 dager fremover.</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-03-25T07:15:00</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT10M</ExecutionTimeLimit>
    <Enabled>true</Enabled>
    <StartWhenAvailable>true</StartWhenAvailable>
  </Settings>
  <Actions>
    <Exec>
      <Command>wscript.exe</Command>
      <Arguments>//nologo C:\projects\repos\dutching\run_sync_results_hidden.vbs</Arguments>
    </Exec>
  </Actions>
</Task>
'@

Register-ScheduledTask -TaskName 'DutchingSyncResults' -TaskPath '\dutching\' -Xml $xmlSyncResults -Force | Out-Null
Write-Host "Registrert: DutchingSyncResults (07:15 daglig, 7d bakover + 7d fremover)"

# ── Jobb 5: Daglig DB-backup kl. 09:00 ──────────────────────────────────────
Unregister-ScheduledTask -TaskName 'DutchingBackup' -TaskPath '\dutching\' -Confirm:$false -ErrorAction SilentlyContinue

$xmlBackup = @'
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Daglig backup av dutching.db og poisson_fits.db til NAS kl. 09:00.</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-03-26T09:00:00</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT10M</ExecutionTimeLimit>
    <Enabled>true</Enabled>
    <StartWhenAvailable>true</StartWhenAvailable>
  </Settings>
  <Actions>
    <Exec>
      <Command>powershell.exe</Command>
      <Arguments>-NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File C:\projects\repos\dutching\backup_db.ps1</Arguments>
    </Exec>
  </Actions>
</Task>
'@

Register-ScheduledTask -TaskName 'DutchingBackup' -TaskPath '\dutching\' -Xml $xmlBackup -Force | Out-Null
Write-Host "Registrert: DutchingBackup (09:00 daglig -> NAS)"

# ── Status ───────────────────────────────────────────────────────────────────
Write-Host ""
Get-ScheduledTask -TaskPath '\dutching\' | Get-ScheduledTaskInfo | Select-Object TaskName, NextRunTime | Format-Table -AutoSize
