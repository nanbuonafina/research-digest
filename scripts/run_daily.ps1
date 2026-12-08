<#
.SYNOPSIS
    Runs a Research Digest command (default: the daily pipeline) with the
    project's virtual environment, appending all output to a dated log file.

.DESCRIPTION
    Used by the Windows Task Scheduler (see setup_scheduler.ps1) and safe to run
    manually. The exit code of the Python command is propagated, so the
    scheduler's "Last Run Result" reflects failures (0 = OK, 1 = failure,
    2 = configuration error).

.EXAMPLE
    .\scripts\run_daily.ps1                       # daily pipeline, trigger=manual
    .\scripts\run_daily.ps1 -Trigger scheduled    # what the scheduled task runs
    .\scripts\run_daily.ps1 -Command status
#>
[CmdletBinding()]
param(
    [ValidateSet('manual', 'scheduled')]
    [string]$Trigger = 'manual',

    [ValidateSet('daily', 'collect', 'generate-digest', 'send-digest', 'status', 'check', 'profile-sync')]
    [string]$Command = 'daily',

    [int]$LogRetentionDays = 30
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $ProjectRoot

$Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$LogDir = Join-Path $ProjectRoot 'logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogFile = Join-Path $LogDir ("scheduler-{0}.log" -f (Get-Date -Format 'yyyy-MM-dd'))

function Write-RunLog([string]$Message) {
    $line = "{0} [run_daily.ps1] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8
    Write-Host $line
}

if (-not (Test-Path -LiteralPath $Python)) {
    Write-RunLog "ERROR: virtual environment not found at $Python. See docs/setup.md."
    exit 2
}
if (-not (Test-Path -LiteralPath (Join-Path $ProjectRoot '.env'))) {
    Write-RunLog "WARNING: .env not found; relying on process environment variables."
}

# UTF-8 end to end (titles contain accents and symbols).
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'

Write-RunLog "START command=$Command trigger=$Trigger user=$env:USERNAME"
$started = Get-Date

# cmd.exe redirection keeps stderr as plain text (PowerShell 5.1 would wrap each
# stderr line from a native program in an ErrorRecord).
$cmdLine = "`"$Python`" -m src.main --trigger $Trigger $Command >> `"$LogFile`" 2>&1"
& cmd.exe /d /c $cmdLine
$exitCode = $LASTEXITCODE

$elapsed = [int]((Get-Date) - $started).TotalSeconds
Write-RunLog "END command=$Command exit_code=$exitCode duration_s=$elapsed"

# Housekeeping: scheduler logs older than the retention window.
Get-ChildItem -LiteralPath $LogDir -Filter 'scheduler-*.log' -ErrorAction SilentlyContinue |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$LogRetentionDays) } |
    Remove-Item -Force -ErrorAction SilentlyContinue

exit $exitCode
