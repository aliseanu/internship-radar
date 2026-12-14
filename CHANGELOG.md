# Changelog

All notable changes to this project are documented here, grouped by milestone.
Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); every milestone is
tagged in git (`m1`, `m2`, ...).

## [Unreleased]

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
