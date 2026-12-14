# Praktikums-Radar

A data pipeline that collects internship, working-student and entry-level postings from the
public career APIs of tech companies, stores them with full history in PostgreSQL, extracts
structured requirements with an LLM, and matches every posting against a candidate profile with
an explainable rating. The data is exposed to AI agents through an MCP server and to humans
through a Streamlit dashboard.

> **Status:** work in progress. This README only describes what is already implemented;
> see the roadmap below and [`CHANGELOG.md`](CHANGELOG.md) for details per milestone.

## Roadmap

| Milestone | Scope | Status |
|---|---|---|
| M1 | Project skeleton, PostgreSQL schema, migrations, CI | ✅ done (`m1`) |
| M2 | Source adapters (Greenhouse, Eightfold, Workday), history tracking, run log | ⏳ next |
| M3 | LLM enrichment with structured output, skill normalisation, evaluation set | planned |
| M4 | Explainable profile matching | planned |
| M5 | Streamlit dashboard | planned |
| M6 | MCP server for agents | planned |
| M7 | Daily automation, documentation | planned |

## Why

Internship postings of large tech companies are spread over dozens of career sites. Deadlines
are rarely stated, postings disappear without notice, and the skills that are really in demand
only become visible after reading every posting by hand.

## Architecture (planned)

```mermaid
flowchart LR
    S[Public career APIs<br/>Greenhouse, Eightfold, Workday] --> F[fetch]
    F --> DB[(PostgreSQL)]
    DB --> E[enrich<br/>LLM extraction] --> DB
    DB --> M[match<br/>rule-based profile match] --> DB
    DB --> D[Streamlit dashboard]
    DB --> MCP[MCP server] --> A[AI agents]
```

## Quick start (local)

Requirements: [uv](https://docs.astral.sh/uv/), Docker Desktop.

```powershell
uv sync                                  # create .venv with Python 3.12 and all dependencies
copy .env.example .env                   # adjust if needed
docker compose up -d                     # local PostgreSQL on port 5432
uv run python -m radar migrate           # apply SQL migrations
uv run python -m radar migrate --status  # show applied migrations
```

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

## Legal and fairness

Only publicly accessible postings are collected. Before a source is added, its `robots.txt` and
terms of use are checked and documented in [`docs/sources.md`](docs/sources.md). At most one run
per day, pauses between requests, an honest User-Agent, no bypassing of bot protection, and no
personal data of recruiters.

## License

MIT
