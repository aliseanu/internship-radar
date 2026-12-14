"""SQL for the enrichment step: what is pending, and how a result is stored."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from radar.llm.schema import Extraction
from radar.skills import Taxonomy

Conn = psycopg.Connection[Any]


@dataclass(frozen=True)
class PendingJob:
    job_id: int
    company: str
    title: str
    description_hash: str
    description_raw: str
    reference_date: date
    locations: list[str]


# Open postings whose *current* text has no enrichment yet for this model + prompt version.
# The cache key (description_hash, model, prompt_version) means: unchanged text is never sent to
# the LLM twice; a changed text or a new prompt version makes the posting pending again.
PENDING_SQL = """
SELECT j.id, c.name, j.title, j.current_hash, v.description_raw,
       coalesce(j.posted_at, v.fetched_at::date) AS reference_date,
       coalesce((SELECT array_agg(l.raw ORDER BY l.id) FROM job_locations l WHERE l.job_id = j.id),
                '{}') AS locations
FROM jobs j
JOIN companies c ON c.id = j.company_id
JOIN LATERAL (
    SELECT description_raw, fetched_at
    FROM job_versions
    WHERE job_id = j.id AND description_hash = j.current_hash
    ORDER BY fetched_at DESC
    LIMIT 1
) v ON true
WHERE j.closed_at IS NULL
  AND NOT EXISTS (
      SELECT 1 FROM job_enrichment e
      WHERE e.job_id = j.id
        AND e.description_hash = j.current_hash
        AND e.model = %(model)s
        AND e.prompt_version = %(prompt_version)s
  )
ORDER BY j.first_seen_at DESC, j.id
LIMIT %(limit)s
"""


def pending_jobs(conn: Conn, model: str, prompt_version: int, limit: int) -> list[PendingJob]:
    rows = conn.execute(
        PENDING_SQL, {"model": model, "prompt_version": prompt_version, "limit": limit}
    ).fetchall()
    return [PendingJob(*row) for row in rows]


def count_pending(conn: Conn, model: str, prompt_version: int) -> int:
    sql = f"SELECT count(*) FROM ({PENDING_SQL}) AS p"  # noqa: S608 - constant SQL, no user input
    row = conn.execute(
        sql, {"model": model, "prompt_version": prompt_version, "limit": None}
    ).fetchone()
    assert row is not None  # noqa: S101
    return int(row[0])


def sync_skills(conn: Conn, taxonomy: Taxonomy) -> dict[str, int]:
    """Mirror config/skills.yaml into `skills` and `skill_aliases`; return name -> id."""
    ids: dict[str, int] = {}
    for name, category in taxonomy.categories.items():
        row = conn.execute(
            """
            INSERT INTO skills (canonical_name, category) VALUES (%s, %s)
            ON CONFLICT (canonical_name) DO UPDATE SET category = EXCLUDED.category
            RETURNING id
            """,
            (name, category),
        ).fetchone()
        assert row is not None  # noqa: S101
        ids[name] = row[0]
    conn.execute("DELETE FROM skill_aliases")
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO skill_aliases (alias, skill_id) VALUES (%s, %s)",
            [(alias, ids[name]) for alias, name in taxonomy.by_alias.items()],
        )
    return ids


INSERT_ENRICHMENT_SQL = """
INSERT INTO job_enrichment (
    job_id, description_hash, model, prompt_version, extracted_at, job_kind, topic, start_date,
    duration_months_min, duration_months_max, deadline, language, remote, raw_json
) VALUES (
    %(job_id)s, %(description_hash)s, %(model)s, %(prompt_version)s, %(extracted_at)s,
    %(job_kind)s, %(topic)s, %(start_date)s, %(duration_months_min)s, %(duration_months_max)s,
    %(deadline)s, %(language)s, %(remote)s, %(raw_json)s
)
ON CONFLICT (job_id, description_hash, model, prompt_version) DO NOTHING
RETURNING id
"""

UPSERT_UNMAPPED_SQL = """
INSERT INTO unmapped_skills (raw_name, first_seen_at, last_seen_at) VALUES (%s, %s, %s)
ON CONFLICT (raw_name) DO UPDATE SET
    occurrences = unmapped_skills.occurrences + 1,
    last_seen_at = EXCLUDED.last_seen_at
"""


@dataclass(frozen=True)
class SavedEnrichment:
    enrichment_id: int | None  # None: an identical enrichment already existed
    skills: int
    unmapped: list[str]


def save_enrichment(
    conn: Conn,
    *,
    job_id: int,
    description_hash: str,
    model: str,
    prompt_version: int,
    extraction: Extraction,
    raw_json: dict[str, Any],
    taxonomy: Taxonomy,
    skill_ids: dict[str, int],
    extracted_at: datetime,
) -> SavedEnrichment:
    """Store one validated extraction with its normalized skills (caller owns the transaction)."""
    row = conn.execute(
        INSERT_ENRICHMENT_SQL,
        {
            "job_id": job_id,
            "description_hash": description_hash,
            "model": model,
            "prompt_version": prompt_version,
            "extracted_at": extracted_at,
            "job_kind": extraction.job_kind,
            "topic": extraction.topic,
            "start_date": extraction.start_date,
            "duration_months_min": extraction.duration_months_min,
            "duration_months_max": extraction.duration_months_max,
            "deadline": extraction.deadline,
            "language": extraction.language,
            "remote": extraction.remote,
            "raw_json": Jsonb(raw_json),
        },
    ).fetchone()
    if row is None:
        return SavedEnrichment(None, 0, [])
    enrichment_id = int(row[0])

    must = taxonomy.map_many(extraction.skills_must)
    nice = taxonomy.map_many(extraction.skills_nice)
    requirement: dict[str, str] = {name: "nice" for name in nice.canonical}
    requirement.update({name: "must" for name in must.canonical})  # must wins
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO job_skills (enrichment_id, skill_id, requirement) VALUES (%s, %s, %s)",
            [(enrichment_id, skill_ids[name], req) for name, req in requirement.items()],
        )
        unmapped = list(dict.fromkeys(must.unmapped + nice.unmapped))
        cur.executemany(UPSERT_UNMAPPED_SQL, [(u, extracted_at, extracted_at) for u in unmapped])
    return SavedEnrichment(enrichment_id, len(requirement), unmapped)
