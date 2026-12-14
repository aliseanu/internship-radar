# Changelog

All notable changes to this project are documented here, grouped by milestone.
Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); every milestone is
tagged in git (`m1`, `m2`, ...).

## [Unreleased]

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
