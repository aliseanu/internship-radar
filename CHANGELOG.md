# Changelog

All notable changes to this project are documented here, grouped by milestone.
Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); every milestone is
tagged in git (`m1`, `m2`, ...).

## [Unreleased]

### Added
- Queries ("Rückfragen"): the local model summarises what a company asks for in one sentence
  (prompt version 2, field `frage`); the dashboard shows open queries with the summary and a
  link to the mail in Gmail, and closes them as answered or irrelevant, back to the status
  before (migration `0007_application_questions.sql`, decision D29).

### Changed
- MCP tools report expected failures in words the agent can pass on (database not reachable,
  migration missing, unknown posting) instead of a bare "Error executing tool".

## [m6] – 2026-12-16 – MCP server for AI agents

### Added
- MCP server (`radar mcp`, stdio) with read-only tools `search_jobs`, `get_job`,
  `new_jobs_since`, `skill_trends`, `list_companies` over public posting data.
- Migration `0006_agent_views.sql`: schema `agent` with views of postings and descriptions,
  role `radar_agent` that can read only these views; tests that private tables are refused.
- Dashboard forms: enter an application ("+ Bewerbung"), edit all fields, change the status
  with a note; delete only applications the mail run created by mistake. Form token and origin
  check against cross-site requests; pages keep their read-only session.
- The daily mail run creates an application when an acknowledgement (or a later step) arrives
  from a company without one; marked "auto" in the dashboard (migration
  `0005_application_origin.sql`, column `created_by`).
- README: new introduction (radar and tracker), highlights, current architecture and
  screenshots of invented demo data (`docs/images/`); demo data now has 56 applications and
  60 rated postings.

### Changed
- Project renamed to Internship Radar; milestones swapped (M6 MCP server, M7 more sources).

## [m5] – 2026-12-15 – Application tracker and dashboard

### Added
- Application tracker: tables for applications, status history and processed mails
  (migration `0004_applications.sql`); `radar applications import | list`.
- Mail classification with a local model (Ollama): cleaning, rule-based pre-filter
  (`config/mail.yaml`), schema-forced JSON, one retry on invalid answers.
- Gmail access, read-only (`radar mail login`), and a reference test against known
  application statuses (`radar mail reference-template | test`).
- LLM provider per task (`LLM_PROVIDER`, `LLM_PROVIDER_MAIL`); mails never go to a cloud model
  unless explicitly allowed. Ollama options `think`, `num_ctx`, `num_predict`, own timeout.
- Daily mail run `radar mail check`: only mails since the last run, status rules and
  appointments applied, changes and an overview with `NEU` markers;
  `scripts/daily-mail-check.ps1` and `scripts/register-mail-task.ps1` for Windows Task
  Scheduler.
- Read-only dashboard `radar dashboard` (FastAPI + Jinja2) in the look of the earlier artifact:
  key figures, upcoming appointments, application sheet with status colours, search and sheet
  tabs, detail page with history and assigned mails, unassigned application mails, postings tab
  with the radar matches. Home network only with `DASHBOARD_PASSWORD`.
- Mini PC setup: `scripts/export-database.ps1`, `scripts/minipc/setup-database.ps1`,
  `scripts/minipc/register-dashboard-task.ps1`, guide `docs/minipc.md`.

### Fixed
- Pre-filter: an application word in the subject now beats the sender rules (one company sends
  receipt confirmations and job alerts from the same "jobalerts" domain). New search term
  `applying`.

## [m4] – 2026-12-14 – Explainable profile matching

### Added
- Candidate profile (`profile/profile.yaml`, git-ignored; public demo
  `profile/profile.example.yaml`) with wishes (kind, topics, start, duration, places, language,
  title words) and skills (`have`, `learning`).
- Rule-based matching without any LLM: wishes and skill fit evaluated separately, every violated
  wish named, explanation text per posting; ratings strong / partial / weak.
- `python -m radar match [--profile PATH] [--top N] [--all]`, stored in `profile_matches`
  (migration `0003_match_details.sql`: `fits_wishes`, `wish_violations`, `learning_skills`,
  `score`).
- Project focus `config/focus.yaml`: school internships and clearly non-tech titles are not
  stored, enriched or rated.
- SQL queries: best matches, most frequently missing skills.

## [m3] – 2026-12-14 – LLM enrichment and evaluation

### Added
- `python -m radar enrich [--limit N]`: extracts kind, topic, start, duration, deadline,
  language, remote policy and required/optional skills from new or changed postings.
- Provider layer for Gemini (REST `generateContent`, JSON mode) and Ollama, selected with
  `LLM_PROVIDER`; `none` keeps the project working without an LLM.
- Provider-neutral JSON schema plus Pydantic validation of every answer; cache by
  (text hash, model, prompt version); one transaction per posting.
- Curated skill taxonomy `config/skills.yaml` with aliases; unknown skills are counted in
  `unmapped_skills`.
- Evaluation set of 16 hand-labelled postings, recorded model answers and
  `python -m radar eval [--from-db | --live] [--mistakes]`.
- SQL queries: most requested skills, postings by kind and topic.

### Changed
- Default model `gemini-3.5-flash-lite` (`gemini-2.5-flash` was shut down on 2026-12-01;
  `gemini-3.6-flash` was overloaded in the first live test).

## [m2] – 2026-12-14 – First pipeline: sources, history, run log

### Added
- Source adapters for Greenhouse (public Job Board API), Eightfold and Workday career sites,
  all producing one common `JobPosting` model; companies configured in
  `config/companies.yaml` (validated, no code change needed to add one).
- Polite HTTP client: honest User-Agent, ≥ 2 s pause per host, retries with exponential backoff
  only for 429/5xx/network errors, no retry and no workaround on 401/403/CAPTCHA.
- RFC 9309 robots.txt evaluation (longest match wins) and `python -m radar sources check`.
- Rule-based title filter and a gazetteer (`config/regions.yaml`) that maps locations to city,
  federal state and country, so details are only fetched for relevant postings in Germany.
- `python -m radar fetch [--company SLUG] [--force]`: stores postings with history
  (new / changed / closed / re-opened), one transaction per company, run log per company, and
  at most one successful run per 20 hours.
- Migration `0002_job_deadline.sql` (deadline stated by the source system).
- First analytical SQL queries in `sql/queries/`, each tested against the schema.
- Source review in `docs/sources.md`; NVIDIA and Adobe excluded because their terms of use
  prohibit scraping / data mining.

### Changed
- Local database URLs use `127.0.0.1` instead of `localhost` (avoids a ~2 s IPv6 fallback per
  connection on Windows).

## [m1] – 2026-12-14 – Project skeleton and database schema

### Added
- Python 3.12 project managed by `uv`, with `ruff` (lint + format), `mypy --strict` and `pytest`.
- PostgreSQL schema as a plain SQL migration (`sql/migrations/0001_init.sql`): companies, jobs
  with history (`job_versions`), locations, LLM enrichment, skill taxonomy with aliases, profile
  matches and a per-company run log.
- Migration runner with per-file transactions, SHA-256 checksums that reject edited migrations,
  and a PostgreSQL advisory lock against concurrent runs.
- CLI: `python -m radar migrate [--status]`.
- Test suite: unit tests plus database tests that each run in a freshly created temporary
  database.
- GitHub Actions CI: lint, format check, type check and tests against a PostgreSQL service.
- `docker-compose.yml` for a local PostgreSQL, `.env.example`, design decisions
  (`docs/decisions.md`) and the source-check template (`docs/sources.md`).
