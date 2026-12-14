# Registers the daily mail run in Windows Task Scheduler for the current user.
# Usage: .\scripts\register-mail-task.ps1 [-At 07:30]
# Runs again safely: an existing task with the same name is replaced.

param([string]$At = "07:30")

$root = Split-Path -Parent $PSScriptRoot
$script = Join-Path $root "scripts\daily-mail-check.ps1"
$name = "Praktikums-Radar Mail-Check"

$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`"" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At $At
# StartWhenAvailable: catch up a run that was missed because the PC was off.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Hours 3) -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Description "Reads new application mails (Gmail read-only), classifies them locally." `
    -Force | Out-Null
Get-ScheduledTask -TaskName $name | Get-ScheduledTaskInfo |
    Select-Object TaskName, NextRunTime
