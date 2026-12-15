# Mini PC: start the dashboard automatically when you log on, reachable in the home network.
# Run once in an *administrator* PowerShell from the project folder:
#
#   .\scripts\minipc\register-dashboard-task.ps1 [-Port 8050]
#
# Requires DASHBOARD_HOST=0.0.0.0 and DASHBOARD_PASSWORD in .env (the dashboard refuses to listen
# on the network without a password). Opens the port in the Windows firewall for the local
# subnet and private networks only.

param([int]$Port = 8050)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$name = "Praktikums-Radar Dashboard"

$uv = (Get-Command uv -ErrorAction Stop).Source
$action = New-ScheduledTaskAction -Execute $uv `
    -Argument "run python -m radar dashboard --port $Port" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
# No time limit and restart on failure: the dashboard is a long-running server.
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Description "Read-only dashboard of the Praktikums-Radar (home network, password protected)." `
    -Force | Out-Null

$rule = "Praktikums-Radar Dashboard ($Port)"
if (-not (Get-NetFirewallRule -DisplayName $rule -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName $rule -Direction Inbound -Protocol TCP -LocalPort $Port `
        -RemoteAddress LocalSubnet -Profile Private -Action Allow | Out-Null
}
Start-ScheduledTask -TaskName $name
$ip = (Get-NetIPAddress -AddressFamily IPv4 -PrefixOrigin Dhcp, Manual -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike "169.*" } | Select-Object -First 1).IPAddress
Write-Output "Dashboard task registered and started: http://${ip}:$Port (user name: anything, password: DASHBOARD_PASSWORD)"
