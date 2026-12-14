"""The `match` stage: rate every open, enriched posting against one profile.

The profile is read locally and never leaves the computer. Results replace the previous results
of the same profile in one transaction, so the table always reflects the current profile and the
current postings.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import psycopg

from radar.db import repository as repo
from radar.filters import is_relevant_title
from radar.matching import JobFacts, JobLocation, MatchResult, match
from radar.profile import Profile

log = logging.getLogger(__name__)

# Latest enrichment of the *current* text of every open posting, with its skills and places.
CANDIDATES_SQL = """
WITH latest AS (
    SELECT DISTINCT ON (e.job_id) e.*
    FROM job_enrichment e
    JOIN jobs j ON j.id = e.job_id AND e.description_hash = j.current_hash
    WHERE j.closed_at IS NULL
    ORDER BY e.job_id, e.extracted_at DESC
)
SELECT l.job_id, l.id, j.title, c.name, j.url,
       l.job_kind, l.topic, l.start_date, coalesce((l.raw_json ->> 'start_asap')::boolean, false),
       l.duration_months_min, l.duration_months_max, l.language, l.remote,
       coalesce((SELECT array_agg(s.canonical_name) FROM job_skills js
                 JOIN skills s ON s.id = js.skill_id
                 WHERE js.enrichment_id = l.id AND js.requirement = 'must'), '{}'),
       coalesce((SELECT array_agg(s.canonical_name) FROM job_skills js
                 JOIN skills s ON s.id = js.skill_id
                 WHERE js.enrichment_id = l.id AND js.requirement = 'nice'), '{}'),
       coalesce((SELECT array_agg(ARRAY[loc.city, loc.state, loc.country])
                 FROM job_locations loc WHERE loc.job_id = l.job_id), '{}')
FROM latest l
JOIN jobs j ON j.id = l.job_id
JOIN companies c ON c.id = j.company_id
"""

INSERT_MATCH_SQL = """
INSERT INTO profile_matches (
    job_id, profile_id, profile_version, enrichment_id, matched_skills, missing_must,
    missing_nice, learning_skills, rating, score, fits_wishes, wish_violations, explanation,
    computed_at
) VALUES (
    %(job_id)s, %(profile_id)s, %(profile_version)s, %(enrichment_id)s, %(matched)s,
    %(missing_must)s, %(missing_nice)s, %(learning)s, %(rating)s, %(score)s, %(fits_wishes)s,
    %(wish_violations)s, %(explanation)s, %(computed_at)s
)
"""


@dataclass(frozen=True)
class RatedJob:
    job_id: int
    company: str
    title: str
    url: str
    result: MatchResult


@dataclass
class MatchSummary:
    run_id: int
    profile_id: str
    rated: list[RatedJob] = field(default_factory=list)
    open_without_enrichment: int = 0
    outside_focus: int = 0

    def ranked(self) -> list[RatedJob]:
        """Postings that fit the wishes first, then by skill score."""
        return sorted(self.rated, key=lambda r: (not r.result.fits_wishes, -r.result.score))


def _facts(row: tuple[Any, ...]) -> JobFacts:
    return JobFacts(
        title=row[2],
        job_kind=row[5],
        topic=row[6],
        start_date=row[7],
        start_asap=row[8],
        duration_months_min=row[9],
        duration_months_max=row[10],
        language=row[11],
        remote=row[12],
        skills_must=frozenset(row[13]),
        skills_nice=frozenset(row[14]),
        locations=tuple(JobLocation(*loc) for loc in row[15]),
    )


def run_match(
    database_url: str,
    profile: Profile,
    categories: dict[str, str],
    *,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> MatchSummary:
    with psycopg.connect(database_url, autocommit=True) as conn:
        run_id = repo.start_run(conn, "match", now())
        summary = MatchSummary(run_id=run_id, profile_id=profile.id)
        try:
            computed_at = now()
            with conn.transaction():
                conn.execute("DELETE FROM profile_matches WHERE profile_id = %s", (profile.id,))
                for row in conn.execute(CANDIDATES_SQL).fetchall():
                    if not is_relevant_title(row[2]):  # outside config/focus.yaml
                        summary.outside_focus += 1
                        continue
                    result = match(_facts(row), profile, categories)
                    summary.rated.append(RatedJob(row[0], row[3], row[2], row[4], result))
                    conn.execute(
                        INSERT_MATCH_SQL,
                        {
                            "job_id": row[0],
                            "profile_id": profile.id,
                            "profile_version": profile.version,
                            "enrichment_id": row[1],
                            "matched": result.matched,
                            "missing_must": result.missing_must,
                            "missing_nice": result.missing_nice,
                            "learning": result.learning,
                            "rating": result.rating,
                            "score": result.score,
                            "fits_wishes": result.fits_wishes,
                            "wish_violations": result.wish_violations,
                            "explanation": result.explanation,
                            "computed_at": computed_at,
                        },
                    )
            count = conn.execute("SELECT count(*) FROM jobs WHERE closed_at IS NULL").fetchone()
            summary.open_without_enrichment = (
                (count[0] if count else 0) - len(summary.rated) - summary.outside_focus
            )
        except Exception:
            repo.finish_run(conn, run_id, "failed")
            raise
        repo.finish_run(conn, run_id, "ok")
    log.info("profile %s: %d postings rated", profile.id, len(summary.rated))
    return summary
