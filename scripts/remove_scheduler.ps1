<#
.SYNOPSIS
    Removes the Research Digest scheduled task. Logs, data and the database are untouched.

.EXAMPLE
    .\scripts\remove_scheduler.ps1
#>
[CmdletBinding()]
param(
    [string]$TaskName = 'ResearchDigestDaily',
    [string]$TaskPath = '\ResearchDigest\'
)

$ErrorActionPreference = 'Stop'
$task = Get-ScheduledTask -TaskName $TaskName -TaskPath $TaskPath -ErrorAction SilentlyContinue
if (-not $task) {
    Write-Host "Task $TaskPath$TaskName is not registered; nothing to do."
    return
}
Unregister-ScheduledTask -TaskName $TaskName -TaskPath $TaskPath -Confirm:$false
Write-Host "Task $TaskPath$TaskName removed."
