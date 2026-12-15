# Development PC: dump the Docker database to data/backup/ (git-ignored), e.g. to move it to the
# mini PC. The dump contains private data (applications, mail subjects): copy it directly, do not
# upload it anywhere.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$dir = Join-Path $root "data\backup"
New-Item -ItemType Directory -Force $dir | Out-Null
$file = Join-Path $dir ("radar-" + (Get-Date -Format "yyyyMMdd-HHmm") + ".dump")

# Custom format (-Fc): compressed, restorable with pg_restore into any PostgreSQL >= 17.
docker exec radar-postgres pg_dump -U radar -d radar -Fc -f /tmp/radar.dump
docker cp radar-postgres:/tmp/radar.dump $file
docker exec radar-postgres rm /tmp/radar.dump

$size = [math]::Round((Get-Item $file).Length / 1KB)
Write-Output "Dump written: $file ($size KB)"
