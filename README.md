# Internship Radar

A personal job-search system for internships and working-student roles, in two parts:

1. **Radar:** collects postings from the public career APIs of tech companies, stores them with
   full history in PostgreSQL, extracts structured requirements with an LLM and rates every
   posting against a candidate profile with an explainable, rule-based match.
2. **Application tracker:** reads application mails from Gmail (read-only), classifies them with
   a **local** language model and keeps the status of every application up to date: received,
   interview, offer, rejection. Mail text never leaves the home network.

Both share one database and a dashboard that runs on an always-on mini PC in the home network.

> **Status:** in daily use; work in progress (6 of 8 milestones done). This README only
> describes what is implemented; see the roadmap and [`CHANGELOG.md`](CHANGELOG.md) for details
> per milestone.
> All screenshots show **invented demo data**.

![Applications sheet with key figures, upcoming interviews and coloured status cells](docs/images/applications.png)

<table>
<tr>
<td width="55%"><img src="docs/images/postings.png" alt="Postings rated against the profile: fit, missing skills, violated wishes, application status"></td>
<td width="45%"><img src="docs/images/application-detail.png" alt="Detail of one application: status, appointment, history and assigned mails"></td>
</tr>
<tr>
<td>Postings rated against the profile: missing must-have skills and violated wishes are named.</td>
<td>One application: status change, history (mail / by hand) and the mails the model assigned.</td>
</tr>
</table>

## Highlights

* **Privacy by design:** mails are classified by a local model (Ollama); the code refuses a
  cloud model for mails. The database stores subject, sender domain and the model's answer,
  never the mail body. Gmail access is read-only by scope and by code (GET requests only).
* **Agent access with least privilege:** an MCP server lets an AI agent search the postings.
  It runs under its own database role that can read a few views of public posting data and
  nothing else; applications, mails and the profile are out of reach by database rights.
* **Explainable matching** instead of a black box: every rating can be recomputed by hand
  ("4 of 5 required skills, missing: Kubernetes"); the private profile is never sent to an LLM.
* **Measured, not assumed:** an evaluation set for the LLM extraction and a reference test for
  the mail classifier against applications with a known status.
* **Robust daily runs:** idempotent (a second run changes nothing), every mail committed on its
  own, failed mails retried, history of every posting kept.
* **Engineering basics:** hand-written SQL with versioned migrations, typed Python (mypy strict),
  220+ tests against a real PostgreSQL, CI on every push, decisions documented in
  [`docs/decisions.md`](docs/decisions.md).

## Roadmap

| Milestone | Scope | Status |
|---|---|---|
| M1 | Project skeleton, PostgreSQL schema, migrations, CI | ✅ done (`m1`) |
| M2 | Source adapters (Greenhouse, Eightfold, Workday), history tracking, run log | ✅ done (`m2`) |
| M3 | LLM enrichment with structured output, skill normalisation, evaluation set | ✅ done (`m3`) |
| M4 | Explainable profile matching | ✅ done (`m4`) |
| M5 | Application tracker (Gmail read-only + local model) and dashboard | ✅ done (`m5`) |
| M6 | MCP server for AI agents (read-only, public posting data only) | ✅ done (`m6`) |
| M7 | More sources, postings view linked to the tracker | ⏳ next |
| M8 | Daily automation of the radar, documentation | planned |

## Why

Internship postings of large tech companies are spread over dozens of career sites. Deadlines
are rarely stated, postings disappear without notice, and the skills that are really in demand
only become visible after reading every posting by hand. Once applications are sent, their
status is scattered over many mails from different applicant tracking systems.

## Architecture

```mermaid
flowchart LR
    S[Public career APIs<br/>Greenhouse, Eightfold, Workday] --> F[fetch]
    F --> DB[(PostgreSQL)]
    DB --> E[enrich<br/>Gemini, public postings only] --> DB
    DB --> M[match<br/>rules + private profile] --> DB
    G[Gmail<br/>read-only] --> C[mail check<br/>pre-filter + local model] --> DB
    DB --> D[Dashboard<br/>FastAPI + Jinja2]
    DB --> P[MCP server<br/>read-only role] --> A[AI agent<br/>e.g. Claude Desktop]
    subgraph Mini PC in the home network
        C
        O[Ollama] --- C
        DB
        D
    end
```

Public data (postings) may go to a cloud LLM; private data (profile, mails) stays local. See
[`docs/minipc.md`](docs/minipc.md) for running everything on a mini PC.

## Quick start (local)

Requirements: [uv](https://docs.astral.sh/uv/), Docker Desktop.

```powershell
uv sync                                  # create .venv with Python 3.12 and all dependencies
copy .env.example .env                   # adjust if needed
docker compose up -d                     # local PostgreSQL on port 5432
uv run python -m radar migrate           # apply SQL migrations
uv run python -m radar migrate --status  # show applied migrations
uv run python -m radar sources check     # robots.txt check for every configured company
uv run python -m radar fetch             # fetch all active companies (max. once per 20 h)
uv run python -m radar enrich           # LLM enrichment of new/changed postings (needs LLM_PROVIDER)
uv run python -m radar eval             # score the enrichment against the evaluation set
uv run python -m radar match            # rate postings against your profile (local, no LLM)
```

`fetch` prints one line per company (found / new / changed / closed) and records the same in the
`runs` and `run_sources` tables.

## Development

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

Database tests need a PostgreSQL server. Set `TEST_DATABASE_URL` (see `.env.example`); every
test session creates and drops its own temporary database. Without it these tests are skipped.

## Data model

The schema is written as plain SQL migrations in [`sql/migrations/`](sql/migrations/), applied by
a small migration runner ([`src/radar/db/migrate.py`](src/radar/db/migrate.py)) that records a
checksum per file and refuses to run if an already applied migration was edited.

### How history is tracked

* Every posting is identified by `(company_id, external_id)`. A single `INSERT ... ON CONFLICT`
  statement with a CTE upserts it and returns whether it was new, changed or re-opened.
* A new row in `job_versions` is written only when the normalised description text changes.
* After a **complete, successful** fetch of a company, its open postings that were not seen are
  closed (`closed_at`). A failing source never closes anything: each company is collected first
  and stored in one transaction.

### Example queries

All files in [`sql/queries/`](sql/queries/) are executed against the schema in the test suite.

```sql
-- Open postings per federal state
SELECT coalesce(l.state, '(unknown / Germany-wide)') AS state,
       count(DISTINCT j.id)                         AS open_jobs
FROM jobs j
JOIN job_locations l ON l.job_id = j.id
WHERE j.closed_at IS NULL AND l.country = 'DE'
GROUP BY 1
ORDER BY open_jobs DESC;
```

More: new postings since the last run, average time online per company, source health,
most requested skills, postings by kind and topic, best matches, skill gaps.

## LLM enrichment

`radar enrich` sends each new or changed posting once to an LLM and stores structured fields:
kind (internship, working student, thesis, entry level), topic, start date, duration, deadline,
language, remote policy, and required / optional skills.

* **Exchangeable provider:** `LLM_PROVIDER=gemini` (Google AI Studio free tier, no billing),
  `ollama` (local model) or `none` (the rest of the pipeline works without an LLM).
* **Validated output:** the model answers in JSON mode with a deliberately simple schema; every
  answer is validated again with Pydantic before it is stored. Invalid answers are counted, never
  stored.
* **Cached:** a posting is sent only once per (text hash, model, prompt version).
* **Normalised skills:** free-text skill names are mapped to canonical names through a curated
  taxonomy ([`config/skills.yaml`](config/skills.yaml)); unknown names are collected for review.
* **Fails fast:** quota (429) and authentication errors stop the run; overload (503) is retried
  with backoff.
* Only public job postings are sent to the LLM, never the private profile.

### Evaluation

[`eval/cases.yaml`](eval/cases.yaml) contains expected values for 16 real postings (all companies,
all job kinds, German and English), written from the posting text before looking at any model
answer. Model answers are recorded in [`eval/responses/`](eval/responses/), so the score is
reproducible offline (`radar eval`).

Result for `gemini-3.5-flash-lite`, prompt version 1 (measured 2026-12-14):

| Field | Correct |
|---|---|
| job kind, topic, language, remote, start "as soon as possible", min. duration, deadline | 16/16 each |
| start date | 15/16 |
| max. duration | 15/16 |
| Skills (canonical names) | precision 95.7 %, recall 90.9 %, F1 93.2 % |

Caveats: 16 cases are a small sample, several fields allow more than one acceptable value for
genuinely ambiguous postings, and skill labels involve judgement. The numbers show that the
extraction is usable and make prompt changes comparable; they are not a benchmark.

## Profile matching

`radar match` rates every open, enriched posting against a candidate profile. It runs locally and
rule-based: **the profile is never sent to an LLM.**

The profile ([`profile/profile.example.yaml`](profile/profile.example.yaml) is a public demo;
your own copy `profile/profile.yaml` is git-ignored) has two parts, which are evaluated separately:

* **Wishes** (hard criteria): job kind, topics, earliest/latest start, duration, cities or federal
  states (remote counts everywhere), posting language, "not for me" title words. Every violated
  wish is named; unknown values (e.g. no start date in the posting) are only noted, never counted
  against a posting.
* **Skills** (`have`, `learning`): required skills weigh 75 %, optional ones 25 %; a skill being
  learned counts half. Listed fields of study are alternatives (one is enough). Spoken languages
  are not scored – almost every posting asks for German or English – but a missing required
  language is a violated wish.

Rating: **strong** from 75 %, **partial** from 50 %, otherwise **weak**. Example output:

```
partial  68%  Infineon: Working Student - AI Program Management (f/m/div)
        Skill fit partial (68%). Required: 4 of 5 (you have Business Informatics, Git, Project
        Management, Python; missing JavaScript). Optional: 1.5 of 5 (you have SQL; learning Docker;
        missing Confluence, Jira, REST APIs). Fits your wishes. Note: start date not stated.
```

Results are stored in `profile_matches` (rating, score, matched / missing / learning skills,
violated wishes, explanation). [`sql/queries/profile_skill_gaps.sql`](sql/queries/profile_skill_gaps.sql)
lists the required skills that are missing most often in fitting postings.

[`config/focus.yaml`](config/focus.yaml) defines the project's focus: titles such as school
internships or occupational safety are not stored, enriched or rated.

## Application tracker

Tracks your own applications: reads application mails from Gmail (**read-only**, scope
`gmail.readonly`), classifies each mail with a **local model** (Ollama, e.g. `qwen3.5:4b` on a
CPU-only mini PC) and updates the status of the matching application. Mail text never leaves
your network: the code refuses a cloud model for mails unless `ALLOW_MAIL_TO_CLOUD=true`. The
database keeps subject, sender domain and the model's answer, never the mail body or a
recruiter's address.

Status flow: `gefunden -> beworben -> eingangsbestaetigung / in_pruefung / rueckfrage ->
interview_einladung -> zusage`, plus `absage` and `zurueckgezogen`, which end a process at any
time. A status never moves backwards; when a mail cannot be assigned to exactly one application,
nothing is changed. An acknowledgement (or a later step such as an interview invitation) from a
company you have no application at yet creates one, marked as created automatically; enter
everything else in the dashboard ("+ Bewerbung").

```powershell
uv run python -m radar applications import   # once: applications from the old tracker export
uv run python -m radar mail login            # once: browser consent, read-only
uv run python -m radar mail check            # daily: new mails since the last run
uv run python -m radar applications list     # overview, NEU = changed in the last 24 hours
```

How a run works: Gmail search for application words since the last successful run (minus one
day; first run: `MAIL_FIRST_RUN_DAYS`, default 90) -> mails handled before are skipped by Gmail
id -> rule-based pre-filter for job alerts and newsletters ([`config/mail.yaml`](config/mail.yaml))
-> local model with a JSON schema -> assignment to an application -> status rules. Every mail is
stored on its own, so an interrupted run keeps its work; mails the model failed on are retried
next time.

**Queries ("Rückfragen"):** for a mail that asks for something (documents, a date, an answer)
the local model also writes a one-sentence summary of the question; only that sentence is
stored, not the mail. The dashboard lists open queries with the summary and a link to the mail
in Gmail (only the message id goes into the link). "Beantwortet" or "Nicht relevant" closes a
query and sets the application back to the status it had before; a later mail with a new status
closes it by itself. A mail that opened a query never reopens it once closed.

`radar mail test` checks the classifier against applications whose status you know
(`referenz/referenz.csv`, private) and writes a report per round.

### Daily mail run (Windows Task Scheduler)

[`scripts/daily-mail-check.ps1`](scripts/daily-mail-check.ps1) runs the check and appends the
output to `data/logs/mail-check.log`. Register it once in PowerShell (adjust the time):

```powershell
$script = Join-Path (Get-Location) "scripts\daily-mail-check.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`"" -WorkingDirectory (Get-Location)
$trigger = New-ScheduledTaskTrigger -Daily -At 07:30
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 3)
Register-ScheduledTask -TaskName "Praktikums-Radar Mail-Check" -Action $action -Trigger $trigger -Settings $settings
```

Or simply run `.\scripts\register-mail-task.ps1 -At 07:30`, which does the same.

`-StartWhenAvailable` catches up a run that was missed because the PC was off. Start it by hand
with `Start-ScheduledTask "Praktikums-Radar Mail-Check"`. While the Google OAuth app is in
"Testing" status, the Gmail login expires after 7 days: run `radar mail login` once a week (the
run stops with that hint when the login has expired). Publishing the app ("In production")
removes the limit, but Google then asks for a public home page and privacy policy.

## Dashboard

```powershell
uv run python -m radar dashboard          # http://127.0.0.1:8050, this PC only
```

A web page in the look of a dark spreadsheet: key figures, upcoming interviews and deadlines,
all applications with coloured status cells (search, sorting, sheet tabs), a detail page with
the status history and the assigned mails, application mails that could not be assigned, and a
postings tab with the radar's matches (an application linked to a posting shows its status
there). "+ Bewerbung" enters an application by hand; the detail page changes the status or all
fields, and deletes an application only if the mail run created it by mistake. Pages read
through a read-only database session; only these forms write, protected by a form token and an
origin check against cross-site requests. To open it from a phone in the home network set
`DASHBOARD_HOST=0.0.0.0` and `DASHBOARD_PASSWORD`; without a password it refuses to listen on
the network. Running everything on an always-on mini PC: [`docs/minipc.md`](docs/minipc.md).

Demo with invented data (separate database, never the real one):
`uv run python -m radar.dashboard.demo postgresql://radar:radar@127.0.0.1:5432/radar_demo`.

## AI agents (MCP)

```powershell
uv run python -m radar mcp                # started by the agent over stdio, not by hand
```

A [Model Context Protocol](https://modelcontextprotocol.io) server, so an AI agent can answer
questions like "Which new AI internships in NRW appeared this week, and which skills do they
ask for?" from the collected data. Read-only tools:

| Tool | Returns |
|---|---|
| `search_jobs` | postings filtered by text, company, skill, city or state, kind, topic, remote |
| `get_job` | one posting with dates, must/nice-to-have skills and the description text |
| `new_jobs_since` | postings that appeared or closed in the last *n* days |
| `skill_trends` | skills most often required by open postings (must/nice, share) |
| `list_companies` | watched companies with their number of open postings |

Whatever a tool returns goes to the agent's model, so the server only sees public posting
data: it switches to the database role `radar_agent`, which may read the views of the schema
`agent` (migration `0006_agent_views.sql`) and nothing else, in a read-only transaction with a
statement timeout. Tools take typed parameters, never SQL. Applications, mails and profile
matches are not reachable; a test checks this against the database rights.

Claude Desktop (`%APPDATA%\Claude\claude_desktop_config.json`), with the path of your clone:

```json
{
  "mcpServers": {
    "internship-radar": {
      "command": "uv",
      "args": ["run", "--directory", "C:\\path\\to\\internship-radar", "radar", "mcp"]
    }
  }
}
```

The server reads `DATABASE_URL` from the `.env` of that folder. If Claude Desktop does not find
`uv`, give its full path (`where.exe uv`).

## Sources

| Type | Companies | How |
|---|---|---|
| Greenhouse | Databricks, Celonis, Capgemini | official public Job Board API |
| Eightfold | Vodafone, Deutsche Telekom, Microsoft, Infineon | public endpoints used by the career sites (`/api/pcsx`, allowed in robots.txt) |
| Workday | Salesforce | public endpoints used by the career site |

Excluded after review: NVIDIA and Adobe (terms of use prohibit scraping / data mining), Tesla
(bot protection). Details in [`docs/sources.md`](docs/sources.md).

## Legal and fairness

Only publicly accessible postings are collected. Before a source is added, its `robots.txt`
(evaluated per RFC 9309) and terms of use are checked and documented in
[`docs/sources.md`](docs/sources.md). Enforced in code: at most one successful run per 20 hours,
≥ 2 s between requests to the same host, an honest User-Agent, no retry or workaround when a site
blocks access. No personal data of recruiters is stored, and full posting texts are not
republished.

## License

MIT
