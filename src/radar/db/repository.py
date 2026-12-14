"""Hand-written SQL for writing pipeline results.

All functions take an open connection; the caller decides about transactions. Values are always
passed as parameters (``%s`` / ``%(name)s``), never formatted into the SQL string.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from radar.config import CompanyConfig
from radar.locations import parse_locations
from radar.models import JobPosting
from radar.text import content_hash, html_to_text

Conn = psycopg.Connection[Any]


@dataclass(frozen=True)
class PersistResult:
    found: int = 0
    new: int = 0
    changed: int = 0
    reopened: int = 0
    closed: int = 0


# ---------------------------------------------------------------------------------------------
# Companies
# ---------------------------------------------------------------------------------------------

UPSERT_COMPANY_SQL = """
INSERT INTO companies (slug, name, source_type, source_config, active)
VALUES (%(slug)s, %(name)s, %(source_type)s, %(source_config)s, %(active)s)
ON CONFLICT (slug) DO UPDATE SET
    name          = EXCLUDED.name,
    source_type   = EXCLUDED.source_type,
    source_config = EXCLUDED.source_config,
    active        = EXCLUDED.active,
    updated_at    = now()
RETURNING id
"""


def sync_companies(conn: Conn, companies: list[CompanyConfig]) -> dict[str, int]:
    """Insert or update every configured company; return ``{slug: id}``.

    Companies removed from the YAML file are not deleted (their history stays), they are only
    marked inactive.
    """
    ids: dict[str, int] = {}
    for company in companies:
        row = conn.execute(
            UPSERT_COMPANY_SQL,
            {
                "slug": company.slug,
                "name": company.name,
                "source_type": company.source_type,
                "source_config": Jsonb(company.source.model_dump(mode="json")),
                "active": company.active,
            },
        ).fetchone()
        assert row is not None  # noqa: S101 - RETURNING always yields a row
        ids[company.slug] = int(row[0])
    conn.execute(
        "UPDATE companies SET active = false, updated_at = now() "
        "WHERE active AND NOT (slug = ANY(%s))",
        ([c.slug for c in companies],),
    )
    return ids


# ---------------------------------------------------------------------------------------------
# Jobs with history
# ---------------------------------------------------------------------------------------------

# The CTE `previous` reads the row as it was *before* this statement (PostgreSQL evaluates all
# parts of one statement against the same snapshot). That lets one round trip both upsert the
# job and tell us whether it was new, changed or re-opened.
UPSERT_JOB_SQL = """
WITH previous AS (
    SELECT id, current_hash, closed_at
    FROM jobs
    WHERE company_id = %(company_id)s AND external_id = %(external_id)s
)
INSERT INTO jobs (company_id, external_id, title, url, employment_type_raw, posted_at,
                  deadline, first_seen_at, last_seen_at, current_hash)
VALUES (%(company_id)s, %(external_id)s, %(title)s, %(url)s, %(employment_type_raw)s,
        %(posted_at)s, %(deadline)s, %(seen_at)s, %(seen_at)s, %(hash)s)
ON CONFLICT (company_id, external_id) DO UPDATE SET
    title               = EXCLUDED.title,
    url                 = EXCLUDED.url,
    employment_type_raw = EXCLUDED.employment_type_raw,
    posted_at           = COALESCE(EXCLUDED.posted_at, jobs.posted_at),
    deadline            = COALESCE(EXCLUDED.deadline, jobs.deadline),
    last_seen_at        = EXCLUDED.last_seen_at,
    closed_at           = NULL,
    current_hash        = EXCLUDED.current_hash
RETURNING
    jobs.id,
    (SELECT id FROM previous) IS NULL       AS is_new,
    (SELECT current_hash FROM previous)     AS previous_hash,
    (SELECT closed_at FROM previous)        AS previous_closed_at
"""

INSERT_VERSION_SQL = """
INSERT INTO job_versions (job_id, fetched_at, description_raw, description_hash)
VALUES (%s, %s, %s, %s)
"""

# Every posting seen in this run now has last_seen_at = seen_at. Open postings of the company
# with an older last_seen_at were not in the (complete) result, so they disappeared.
CLOSE_MISSING_SQL = """
UPDATE jobs
SET closed_at = %(seen_at)s
WHERE company_id = %(company_id)s
  AND closed_at IS NULL
  AND last_seen_at < %(seen_at)s
"""


def _replace_locations(conn: Conn, job_id: int, posting: JobPosting) -> None:
    conn.execute("DELETE FROM job_locations WHERE job_id = %s", (job_id,))
    for loc in parse_locations(posting.locations):
        conn.execute(
            "INSERT INTO job_locations (job_id, raw, city, state, country) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (job_id, raw) DO NOTHING",
            (job_id, loc.raw, loc.city, loc.state, loc.country),
        )


def persist_company_postings(
    conn: Conn, company_id: int, postings: list[JobPosting], seen_at: datetime
) -> PersistResult:
    """Store the *complete* current result of one company and update the history.

    Must only be called with the full, successful result of a company: postings that are not in
    the list are marked as closed. Run it inside a transaction so a failure leaves no partial
    state.
    """
    new = changed = reopened = 0
    for posting in postings:
        description_hash = content_hash(html_to_text(posting.description_html))
        row = conn.execute(
            UPSERT_JOB_SQL,
            {
                "company_id": company_id,
                "external_id": posting.external_id,
                "title": posting.title,
                "url": posting.url,
                "employment_type_raw": posting.employment_type_raw,
                "posted_at": posting.posted_at,
                "deadline": posting.deadline,
                "seen_at": seen_at,
                "hash": description_hash,
            },
        ).fetchone()
        assert row is not None  # noqa: S101 - RETURNING always yields a row
        job_id, is_new, previous_hash, previous_closed_at = row
        if is_new:
            new += 1
        elif previous_hash != description_hash:
            changed += 1
        if previous_closed_at is not None:
            reopened += 1
        if is_new or previous_hash != description_hash:
            conn.execute(
                INSERT_VERSION_SQL, (job_id, seen_at, posting.description_html, description_hash)
            )
        _replace_locations(conn, job_id, posting)

    closed = conn.execute(
        CLOSE_MISSING_SQL, {"company_id": company_id, "seen_at": seen_at}
    ).rowcount
    return PersistResult(
        found=len(postings), new=new, changed=changed, reopened=reopened, closed=closed
    )


# ---------------------------------------------------------------------------------------------
# Run log
# ---------------------------------------------------------------------------------------------


def start_run(conn: Conn, command: str, started_at: datetime) -> int:
    row = conn.execute(
        "INSERT INTO runs (command, started_at) VALUES (%s, %s) RETURNING id",
        (command, started_at),
    ).fetchone()
    assert row is not None  # noqa: S101 - RETURNING always yields a row
    return int(row[0])


def finish_run(conn: Conn, run_id: int, status: str) -> None:
    conn.execute("UPDATE runs SET finished_at = now(), status = %s WHERE id = %s", (status, run_id))


def record_source(
    conn: Conn,
    run_id: int,
    company_id: int,
    status: str,
    result: PersistResult | None = None,
    error: str | None = None,
    started_at: datetime | None = None,
) -> None:
    r = result or PersistResult()
    conn.execute(
        """
        INSERT INTO run_sources (run_id, company_id, started_at, finished_at, status,
                                 jobs_found, jobs_new, jobs_changed, jobs_closed, error)
        VALUES (%s, %s, COALESCE(%s, now()), now(), %s, %s, %s, %s, %s, %s)
        """,
        (run_id, company_id, started_at, status, r.found, r.new, r.changed, r.closed, error),
    )


def last_successful_run_started_at(conn: Conn, command: str) -> datetime | None:
    row = conn.execute(
        "SELECT max(started_at) FROM runs WHERE command = %s AND status IN ('ok', 'partial')",
        (command,),
    ).fetchone()
    return row[0] if row else None
