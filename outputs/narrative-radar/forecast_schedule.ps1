[CmdletBinding()]
param([switch]$WithoutLogin)

# Update only this experiment's two existing tasks. Run as their ordinary owner.
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = (Get-Item -LiteralPath (Join-Path $root '.venv-harness/Scripts/python.exe')).FullName
$cli = (Get-Item -LiteralPath (Join-Path $root 'forecast_due_cli.py')).FullName
$experiment = '90e460ca31efdb135fef6a66c36aa7e5b27bf0e581de1eaa7382a7c46da8d1da'
$topic = 'topic-361e5270fbf1491f8be60528'
$day = '2026-11-20'
$currentUser = [Security.Principal.WindowsIdentity]::GetCurrent()
$receipt = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $root '.private-social/etf-monitor/forecast-operations/solar-forward-20261120/experiment.json') | ConvertFrom-Json
if ($receipt.id -ne $experiment -or $receipt.topic_id -ne $topic -or $receipt.day -ne $day -or
    $receipt.entry -ne '2026-11-24' -or $receipt.exit -ne '2026-11-30' -or
    [DateTimeOffset]::Parse($receipt.freeze) -ne [DateTimeOffset]::Parse('2026-11-23T21:00:00+08:00')) {
    throw 'The saved experiment does not match the intended forecast window.'
}

function Get-OwnerSid($account) {
    if ($account -match '^S-1-') { return $account }
    return ([Security.Principal.NTAccount]$account).Translate([Security.Principal.SecurityIdentifier]).Value
}

function Test-BackgroundAccess($principal) {
    $key = [Guid]::NewGuid().ToString('N')
    $name = "NarrativeRadar-PV-Probe-$key"
    $scriptPath = Join-Path ([IO.Path]::GetTempPath()) "$name.py"
    $registered = $false
    # Use the same interpreter, public quote providers, working directory and account as the real tasks.
    $code = @"
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
root = Path.cwd()
sys.path.insert(0, str(root))
from backend.adapters.etf_live import ETFLive
folder = root / ".private-social" / "etf-monitor"
receipts = folder / "forecast-operations"
for path in (folder / "forecast-replay.sqlite", receipts / "receipts.sqlite"):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("select 1 from sqlite_master where type='table' limit 1").fetchone():
            sys.exit(21)
with tempfile.TemporaryFile(dir=receipts) as trial:
    trial.write(b"probe")
    trial.flush()
quotes = ETFLive(root)
for symbol, index in (("515790.SH", False), ("000300.SH", True)):
    rows, sources = quotes.daily(symbol, ["2026-11-20"], index=index)
    row = rows.get("2026-11-20", {})
    if not (row.get("close", 0) > 0 and row.get("proof") and any(s.get("status") == "ok" for s in sources)):
        sys.exit(22)
"@
    try {
        [IO.File]::WriteAllText($scriptPath, $code, [Text.Encoding]::UTF8)
        $action = New-ScheduledTaskAction -Execute $python -Argument ('-B "'+$scriptPath+'"') -WorkingDirectory $root
        $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 3)
        Register-ScheduledTask -TaskName $name -Action $action -Settings $settings -Principal $principal | Out-Null
        $registered = $true
        Start-ScheduledTask -TaskName $name
        $limit = [DateTime]::UtcNow.AddMinutes(3)
        do {
            Start-Sleep -Milliseconds 500
            $info = Get-ScheduledTaskInfo -TaskName $name
            $state = (Get-ScheduledTask -TaskName $name).State
            if ($info.LastRunTime.Year -gt 2000 -and $state -notin @('Running','Queued') -and $info.LastTaskResult -notin @(267011,267009)) {
                if ($info.LastTaskResult -ne 0) { throw ('Background access probe failed, Windows result 0x{0:X8}.' -f $info.LastTaskResult) }
                return
            }
        } while ([DateTime]::UtcNow -lt $limit)
        throw 'The background access probe timed out.'
    } finally {
        if ($registered) {
            if ((Get-ScheduledTask -TaskName $name).State -in @('Running','Queued')) {
                Stop-ScheduledTask -TaskName $name
            }
            Unregister-ScheduledTask -TaskName $name -Confirm:$false
        }
        if ([IO.File]::Exists($scriptPath)) { [IO.File]::Delete($scriptPath) }
    }
}

$records = @()
foreach ($mode in @('freeze','settle')) {
    $name = "NarrativeRadar-PV-20261120-$mode-90e460ca"
    $task = Get-ScheduledTask -TaskPath '\' -TaskName $name
    $baseArgs = '-B "'+$cli+'" '+$mode+' '+$experiment+' '+$topic+' '+$day
    $wantedArgs = if ($mode -eq 'settle') { $baseArgs+' --retire-task '+$name } else { $baseArgs }
    if ($task.State -in @('Running','Queued') -or $task.Actions.Count -ne 1 -or
        $task.Actions[0].Execute -ne $python -or $task.Actions[0].WorkingDirectory -ne $root -or
        $task.Actions[0].Arguments -notin @($baseArgs,$wantedArgs) -or
        (Get-OwnerSid $task.Principal.UserId) -ne $currentUser.User.Value -or
        $task.Principal.RunLevel -ne 'Limited' -or $task.Principal.LogonType -notin @('Interactive','S4U')) {
        throw "The current task does not match the expected owner, command or state: $name"
    }
    $schedule = if ($mode -eq 'freeze') { '2026-11-23T21:00:00+08:00' } else { '2026-11-30T15:15:00+08:00' }
    $when = [DateTimeOffset]::Parse($schedule)
    $principal = $task.Principal
    if ($WithoutLogin) {
        $principal = New-ScheduledTaskPrincipal -UserId $currentUser.Name -LogonType S4U -RunLevel Limited
    }
    if ($mode -eq 'freeze') {
        $triggers = @(New-ScheduledTaskTrigger -Once -At $when.LocalDateTime)
        $triggers[0].StartBoundary = $schedule
        # An explicit end boundary makes the one-shot trigger eligible for missed-trigger recovery.
        # The runner uses the original cutoff, including when Windows dispatches it after a restart.
        $triggers[0].EndBoundary = '2036-11-23T21:00:00+08:00'
    } else {
        $daily = New-ScheduledTaskTrigger -Daily -At $when.LocalDateTime
        $logon = New-ScheduledTaskTrigger -AtLogOn -User $currentUser.Name
        $daily.StartBoundary = $schedule
        $logon.StartBoundary = $schedule
        $triggers = @($daily,$logon)
    }
    $action = New-ScheduledTaskAction -Execute $python -Argument $wantedArgs -WorkingDirectory $root
    $settings = $task.Settings
    $settings.StartWhenAvailable = $true
    $settings.WakeToRun = $true
    $settings.DisallowStartIfOnBatteries = $false
    $settings.StopIfGoingOnBatteries = $false
    $records += [pscustomobject]@{
        Mode=$mode; Name=$name; Xml=(Export-ScheduledTask -TaskName $name -TaskPath '\')
        Action=$action; Settings=$settings; Principal=$principal; Triggers=$triggers; Time=$when
        Enabled=$task.Settings.Enabled
    }
}

if ($WithoutLogin) { Test-BackgroundAccess $records[0].Principal }

$changed = @()
try {
    foreach ($record in $records) {
        Set-ScheduledTask -TaskPath '\' -TaskName $record.Name -Action $record.Action -Settings $record.Settings -Trigger $record.Triggers -Principal $record.Principal | Out-Null
        $changed += $record
        $got = Get-ScheduledTask -TaskPath '\' -TaskName $record.Name
        if ($got.Actions.Count -ne 1 -or $got.Actions[0].Execute -ne $python -or $got.Actions[0].WorkingDirectory -ne $root -or
            $got.Actions[0].Arguments -ne $record.Action.Arguments -or $got.Settings.Enabled -ne $record.Enabled -or
            $got.Principal.LogonType -ne $record.Principal.LogonType -or $got.Principal.RunLevel -ne 'Limited' -or
            (Get-OwnerSid $got.Principal.UserId) -ne $currentUser.User.Value -or !$got.Settings.StartWhenAvailable -or
            !$got.Settings.WakeToRun -or $got.Triggers.Count -ne $record.Triggers.Count) { throw "Task verification failed: $($record.Name)" }
        foreach ($trigger in $got.Triggers) {
            if ([DateTimeOffset]::Parse($trigger.StartBoundary) -ne $record.Time) { throw "Trigger time mismatch: $($record.Name)" }
        }
        if ($record.Mode -eq 'freeze') {
            if (!$got.Triggers[0].EndBoundary -or $got.Triggers[0].CimClass.CimClassName -ne 'MSFT_TaskTimeTrigger') { throw 'Freeze recovery boundary is missing.' }
        } else {
            $dailyRead = @($got.Triggers | Where-Object { $_.CimClass.CimClassName -eq 'MSFT_TaskDailyTrigger' })
            $logonRead = @($got.Triggers | Where-Object { $_.CimClass.CimClassName -eq 'MSFT_TaskLogonTrigger' })
            if ($dailyRead.Count -ne 1 -or $dailyRead[0].DaysInterval -ne 1 -or $dailyRead[0].EndBoundary -or
                $logonRead.Count -ne 1 -or (Get-OwnerSid $logonRead[0].UserId) -ne $currentUser.User.Value) { throw 'Settlement recovery triggers do not match.' }
        }
    }
} catch {
    $failure = $_
    $restoreErrors = @()
    foreach ($record in $changed) {
        try {
            Register-ScheduledTask -TaskPath '\' -TaskName $record.Name -Xml $record.Xml -Force | Out-Null
        } catch { $restoreErrors += "$($record.Name): $($_.Exception.Message)" }
    }
    if ($restoreErrors.Count) { throw "Update failed ($failure). Restore errors: $($restoreErrors -join ', ')" }
    throw $failure
}
$records | ForEach-Object {
    [pscustomobject]@{Task=$_.Name; Mode=[string]$_.Principal.LogonType; FirstDue=$_.Time.ToString('o'); Enabled=$_.Enabled}
}
