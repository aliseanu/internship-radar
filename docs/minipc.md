# Running the radar on the mini PC

The mini PC (Windows 11, always on, runs Ollama) becomes the **worker**: database, daily mail
check and dashboard run there. Other devices in the home network only open the dashboard in a
browser. Mail text never leaves the mini PC: Gmail -> mini PC -> local model -> database.

```
Gmail (read-only) ──> mini PC: radar mail check ──> Ollama (localhost)
                                   │
                                   └──> PostgreSQL (localhost only) <── radar dashboard
                                                                           │
                               phone / laptop in the home network ─────────┘  (password)
```

PostgreSQL only listens on `localhost`: everything that uses it runs on the same machine, so the
database is never exposed to the network. Only the dashboard port is opened, for the local
subnet, and it requires a password.

## 1. Install the tools (once)

In PowerShell on the mini PC:

```powershell
winget install Git.Git
winget install astral-sh.uv
winget install PostgreSQL.PostgreSQL.17
```

The PostgreSQL installer asks for a password for the superuser `postgres`; keep it in your
password manager. Leave the port at 5432. Stack Builder is not needed.

## 2. Get the code

The repository is private: log in to GitHub once (`winget install GitHub.cli`, then
`gh auth login`), then

```powershell
gh repo clone aliseanu/internship-radar C:\radar
cd C:\radar
uv sync
```

## 3. Move the data

On the **development PC**:

```powershell
.\scripts\export-database.ps1
```

Copy the dump from `data\backup\` to the mini PC directly (USB stick or a network share; it
contains private data, so do not upload it). Then on the **mini PC**:

```powershell
.\scripts\minipc\setup-database.ps1 -Dump C:\path\to\radar-YYYYMMDD-HHMM.dump
```

## 4. Configuration and Gmail

Copy `.env` from the development PC and change:

```
DATABASE_URL=...            # the line printed by setup-database.ps1
OLLAMA_BASE_URL=http://127.0.0.1:11434
DASHBOARD_HOST=0.0.0.0
DASHBOARD_PASSWORD=...      # a new password of your choice
```

Copy the folder `secrets\` (OAuth client and token) as well, or create a new login with
`uv run python -m radar mail login`. Then check everything once:

```powershell
uv run python -m radar migrate
uv run python -m radar mail check
```

## 5. Daily run and dashboard

```powershell
.\scripts\register-mail-task.ps1 -At 07:30
# in an administrator PowerShell (firewall rule):
.\scripts\minipc\register-dashboard-task.ps1
```

The dashboard is then available at `http://<mini PC address>:8050` (for example
`http://192.168.1.20:8050`); the browser asks for a password (user name: anything).

Finally remove the daily task on the development PC so mails are only processed in one place:

```powershell
Unregister-ScheduledTask -TaskName "Praktikums-Radar Mail-Check"
```

## Updates

New code from the development PC, in `C:\radar` on the mini PC:

```powershell
git pull
uv sync
uv run python -m radar migrate
Stop-ScheduledTask -TaskName "Praktikums-Radar Dashboard"
Start-ScheduledTask -TaskName "Praktikums-Radar Dashboard"
```

The dashboard restarts with the new code; the daily mail task picks it up on its next run.

## Weekly

While the Google OAuth app is in "Testing" status, the Gmail login expires after 7 days. Run
`uv run python -m radar mail login` on the mini PC once a week (it opens a browser there).

## Backups

`pg_dump` of the native installation, for example weekly:

```powershell
& "C:\Program Files\PostgreSQL\17\bin\pg_dump.exe" -h 127.0.0.1 -U radar -d radar -Fc -f D:\backup\radar.dump
```
