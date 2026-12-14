# Praktikums-Radar

A data pipeline that collects internship, working-student and entry-level postings from the
public career APIs of tech companies, stores them with full history in PostgreSQL, extracts
structured requirements with an LLM, and matches every posting against a candidate profile with
an explainable rating. The data is exposed to AI agents through an MCP server and to humans
through a Streamlit dashboard.

> **Status:** work in progress (M2 of 7). This README only describes what is already implemented;
> see the roadmap below and [`CHANGELOG.md`](CHANGELOG.md) for details per milestone.

## Roadmap

| Milestone | Scope | Status |
|---|---|---|
| M1 | Project skeleton, PostgreSQL schema, migrations, CI | ✅ done (`m1`) |
| M2 | Source adapters (Greenhouse, Eightfold, Workday), history tracking, run log | ✅ done (`m2`) |
| M3 | LLM enrichment with structured output, skill normalisation, evaluation set | ⏳ next |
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
uv run python -m radar sources check     # robots.txt check for every configured company
uv run python -m radar fetch             # fetch all active companies (max. once per 20 h)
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

More: new postings since the last run, average time online per company, source health.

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
