# Daily application mail run, meant for Windows Task Scheduler (see README, "Daily mail run").
# Starts the database if needed, runs `radar mail check` and appends the output to
# data/logs/mail-check.log (git-ignored). Read-only on Gmail; mail text goes only to the local model.

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:PYTHONIOENCODING = "utf-8"

$logDir = Join-Path $root "data\logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir "mail-check.log"

function Write-Log([string]$text) { $text | Out-File $log -Append -Encoding utf8 }

Write-Log ""
Write-Log "=== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ==="

# PostgreSQL runs in Docker on the development PC; on a native install this step is skipped.
if (Get-Command docker -ErrorAction SilentlyContinue) {
    docker compose up -d 2>&1 | ForEach-Object { Write-Log "$_" }
}

uv run python -m radar mail check 2>&1 | ForEach-Object { Write-Log "$_" }
$code = $LASTEXITCODE
Write-Log "exit code $code"
exit $code
