<#
.SYNOPSIS
    Registers (or updates) the daily Research Digest task in Windows Task Scheduler.

.DESCRIPTION
    - Daily trigger at SCHEDULER_TIME (from .env, or -Time) interpreted in
      APP_TIMEZONE (default America/Recife) and converted to this computer's
      local time zone.
    - Runs scripts\run_daily.ps1 -Trigger scheduled from the project folder,
      using the project's .venv; output goes to logs\.
    - Starts as soon as possible if a run was missed (computer off/asleep),
      requires network, never runs two instances at once, 1h time limit.
    Re-running the script updates the existing task (-Force).

.PARAMETER Time
    HH:MM (24h) in APP_TIMEZONE. Defaults to SCHEDULER_TIME from .env, else 08:00.

.PARAMETER RunWhetherLoggedOn
    Register with S4U logon so the task also runs when you are logged off
    (requires an elevated/Administrator PowerShell; no password is stored).

.PARAMETER WhatIf
    Show what would be registered without changing anything.

.EXAMPLE
    .\scripts\setup_scheduler.ps1
    .\scripts\setup_scheduler.ps1 -Time 07:30
    .\scripts\setup_scheduler.ps1 -WhatIf
#>
[CmdletBinding()]
param(
    [string]$Time,
    [string]$TaskName = 'ResearchDigestDaily',
    [string]$TaskPath = '\ResearchDigest\',
    [switch]$RunWhetherLoggedOn,
    [switch]$WhatIf
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$RunScript = Join-Path $ProjectRoot 'scripts\run_daily.ps1'
$EnvFile = Join-Path $ProjectRoot '.env'

function Read-DotEnv([string]$Path) {
    $values = @{}
    if (Test-Path -LiteralPath $Path) {
        foreach ($line in Get-Content -LiteralPath $Path -Encoding UTF8) {
            if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$') {
                $values[$Matches[1]] = $Matches[2].Trim().Trim('"').Trim("'")
            }
        }
    }
    return $values
}

# IANA -> Windows time zone ids (Windows PowerShell 5.1 does not know IANA ids).
$IanaToWindows = @{
    'America/Recife'    = 'SA Eastern Standard Time'
    'America/Fortaleza' = 'SA Eastern Standard Time'
    'America/Belem'     = 'SA Eastern Standard Time'
    'America/Maceio'    = 'SA Eastern Standard Time'
    'America/Bahia'     = 'Bahia Standard Time'
    'America/Sao_Paulo' = 'E. South America Standard Time'
    'America/Manaus'    = 'SA Western Standard Time'
    'UTC'               = 'UTC'
    'Etc/UTC'           = 'UTC'
}

$dotenv = Read-DotEnv $EnvFile
if (-not $Time) { $Time = if ($dotenv['SCHEDULER_TIME']) { $dotenv['SCHEDULER_TIME'] } else { '08:00' } }
$AppTz = if ($dotenv['APP_TIMEZONE']) { $dotenv['APP_TIMEZONE'] } else { 'America/Recife' }

if ($Time -notmatch '^([01]\d|2[0-3]):[0-5]\d$') {
    throw "Invalid time '$Time'. Use HH:MM (24h)."
}
if (-not (Test-Path -LiteralPath (Join-Path $ProjectRoot '.venv\Scripts\python.exe'))) {
    throw "Virtual environment not found in $ProjectRoot\.venv. Run the installation steps first (docs/setup.md)."
}
if (-not (Test-Path -LiteralPath $EnvFile)) {
    Write-Warning ".env not found: the task will fail until it is created (copy .env.example)."
}

# Convert HH:MM in APP_TIMEZONE to this machine's local time.
$windowsTzId = $IanaToWindows[$AppTz]
if (-not $windowsTzId) {
    try { $windowsTzId = ([TimeZoneInfo]::FindSystemTimeZoneById($AppTz)).Id } catch { $windowsTzId = $null }
}
$sourceTime = [DateTime]::SpecifyKind((Get-Date).Date.Add([TimeSpan]::Parse($Time)), 'Unspecified')
if ($windowsTzId) {
    $sourceTz = [TimeZoneInfo]::FindSystemTimeZoneById($windowsTzId)
    $utc = [TimeZoneInfo]::ConvertTimeToUtc($sourceTime, $sourceTz)
    $localTime = [TimeZoneInfo]::ConvertTimeFromUtc($utc, [TimeZoneInfo]::Local)
} else {
    Write-Warning "Unknown time zone '$AppTz'; using $Time as local time."
    $localTime = $sourceTime
}

$psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$RunScript`" -Trigger scheduled"
$action = New-ScheduledTaskAction -Execute $psExe -Argument $arguments -WorkingDirectory $ProjectRoot
$trigger = New-ScheduledTaskTrigger -Daily -At $localTime
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -RunOnlyIfNetworkAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1) `
    -RestartCount 2 `
    -RestartInterval (New-TimeSpan -Minutes 15)

$userId = "$env:USERDOMAIN\$env:USERNAME"
$logonType = if ($RunWhetherLoggedOn) { 'S4U' } else { 'Interactive' }
$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType $logonType -RunLevel Limited

$summary = [ordered]@{
    Task          = "$TaskPath$TaskName"
    Schedule      = "daily at $Time ($AppTz) = $($localTime.ToString('HH:mm')) local ($([TimeZoneInfo]::Local.Id))"
    Command       = "$psExe $arguments"
    WorkingDir    = $ProjectRoot
    User          = "$userId ($logonType)"
    Logs          = (Join-Path $ProjectRoot 'logs')
}
$summary.GetEnumerator() | ForEach-Object { '{0,-11}: {1}' -f $_.Key, $_.Value } | Write-Host

if ($WhatIf) {
    Write-Host "`n-WhatIf: nothing was registered."
    return
}

$task = New-ScheduledTask -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
    -Description 'Research Digest: daily arXiv collection, digest generation and e-mail delivery.'
Register-ScheduledTask -TaskName $TaskName -TaskPath $TaskPath -InputObject $task -Force | Out-Null

$registered = Get-ScheduledTask -TaskName $TaskName -TaskPath $TaskPath
$info = $registered | Get-ScheduledTaskInfo
Write-Host "`nTask registered. State: $($registered.State). Next run: $($info.NextRunTime)"
Write-Host "Run it now with:  Start-ScheduledTask -TaskPath '$TaskPath' -TaskName '$TaskName'"
