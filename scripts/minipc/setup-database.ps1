# Mini PC: create the radar database in a native PostgreSQL install and, optionally, restore a
# dump from the development PC. Run once in PowerShell from the project folder:
#
#   .\scripts\minipc\setup-database.ps1 -Dump C:\path\to\radar-YYYYMMDD-HHMM.dump
#
# It asks for two passwords: the one of the PostgreSQL superuser "postgres" (chosen in the
# installer) and a new one for the role "radar". Nothing is stored except what you put into .env.

param(
    [string]$Dump = "",
    [string]$PgBin = ""
)
$ErrorActionPreference = "Stop"

if (-not $PgBin) {
    $PgBin = Get-ChildItem "C:\Program Files\PostgreSQL\*\bin" -Directory -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $PgBin -or -not (Test-Path (Join-Path $PgBin "psql.exe"))) {
    throw "PostgreSQL not found. Install it first (winget install PostgreSQL.PostgreSQL.17) or pass -PgBin."
}
$psql = Join-Path $PgBin "psql.exe"
$restore = Join-Path $PgBin "pg_restore.exe"

$secure = Read-Host "New password for the database role 'radar'" -AsSecureString
$plain = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
    [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
if ($plain.Length -lt 12) { throw "Use at least 12 characters." }
$sqlPassword = $plain.Replace("'", "''")

Write-Output "Creating role and database (psql asks for the 'postgres' password) ..."
& $psql -h 127.0.0.1 -U postgres -d postgres -v ON_ERROR_STOP=1 `
    -c "CREATE ROLE radar LOGIN PASSWORD '$sqlPassword'" `
    -c "CREATE DATABASE radar OWNER radar ENCODING 'UTF8' TEMPLATE template0"
if ($LASTEXITCODE -ne 0) { throw "psql failed (exit $LASTEXITCODE)." }

if ($Dump) {
    Write-Output "Restoring $Dump ..."
    $env:PGPASSWORD = $plain
    & $restore -h 127.0.0.1 -U radar -d radar --no-owner --no-privileges $Dump
    $code = $LASTEXITCODE
    Remove-Item Env:PGPASSWORD
    if ($code -ne 0) { throw "pg_restore failed (exit $code)." }
}

$encoded = [Uri]::EscapeDataString($plain)
Write-Output ""
Write-Output "Done. Put this line into .env (replacing the old DATABASE_URL):"
Write-Output "DATABASE_URL=postgresql://radar:$encoded@127.0.0.1:5432/radar"
Write-Output "Then run: uv run python -m radar migrate"
