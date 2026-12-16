"""Queries for AI agents. They read only the views of the `agent` schema (public posting data).

Every function takes an open connection; `agent_connection` opens one that is read-only and has
switched to the role `radar_agent`, so even a faulty query cannot reach applications, mails or
profile matches: the database itself refuses it.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from typing import Any, Literal

import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row
from pydantic import BaseModel

from radar.text import html_to_text

JobKind = Literal["internship", "working_student", "thesis", "entry_level", "other"]
Topic = Literal[
    "ai",
    "data",
    "consulting",
    "software",
    "cloud",
    "security",
    "hardware",
    "product",
    "business",
    "other",
]
Remote = Literal["onsite", "hybrid", "remote", "unknown"]

#: Longest description returned by `job`; enough for the requirements, short for the context.
MAX_DESCRIPTION_CHARS = 8000
MAX_LIMIT = 100

Conn = psycopg.Connection[DictRow]


@contextmanager
def agent_connection(url: str) -> Iterator[Conn]:
    """A read-only connection with the rights of `radar_agent` and a short statement timeout."""
    options = "-c default_transaction_read_only=on -c statement_timeout=5000"
    with psycopg.connect(url, row_factory=dict_row, autocommit=True, options=options) as conn:
        conn.execute("SET ROLE radar_agent")
        yield conn


class JobSummary(BaseModel):
    job_id: int
    company: str
    title: str
    places: list[str]
    job_kind: str | None
    topic: str | None
    start_date: date | None
    deadline: date | None
    first_seen: date
    closed: date | None
    url: str


class JobDetail(JobSummary):
    posted_at: date | None
    remote: str | None
    language: str | None
    duration_months_min: int | None
    duration_months_max: int | None
    must_skills: list[str]
    nice_skills: list[str]
    enriched: bool
    description: str
    description_truncated: bool


class NewJobs(BaseModel):
    since: date
    new: list[JobSummary]
    closed: list[JobSummary]


class SkillCount(BaseModel):
    skill: str
    jobs: int
    must: int
    nice: int
    share_percent: int


class SkillTrends(BaseModel):
    open_enriched_jobs: int
    skills: list[SkillCount]


class CompanyCount(BaseModel):
    company: str
    open_jobs: int
    newest_posting: date | None


_SUMMARY_COLUMNS = sql.SQL(
    "job_id, company, title, places, job_kind, topic, start_date, deadline, "
    "first_seen_at::date AS first_seen, closed_at::date AS closed, url"
)


def _summary(row: dict[str, Any]) -> JobSummary:
    return JobSummary.model_validate(row)


def _escape(text: str) -> str:
    """Escape the ILIKE wildcards so `text` is matched literally."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _contains(text: str) -> str:
    """Pattern for ILIKE that matches `text` anywhere."""
    return f"%{_escape(text)}%"


def _limit(limit: int) -> int:
    return max(1, min(limit, MAX_LIMIT))


def search_jobs(
    conn: Conn,
    *,
    text: str | None = None,
    company: str | None = None,
    skill: str | None = None,
    place: str | None = None,
    job_kind: JobKind | None = None,
    topic: Topic | None = None,
    remote: Remote | None = None,
    include_closed: bool = False,
    limit: int = 20,
) -> list[JobSummary]:
    """Postings matching all given filters, newest first."""
    conditions: list[sql.Composable] = []
    params: list[Any] = []
    if not include_closed:
        conditions.append(sql.SQL("closed_at IS NULL"))
    if text:
        conditions.append(sql.SQL("(title ILIKE %s OR company ILIKE %s)"))
        params += [_contains(text), _contains(text)]
    if company:
        conditions.append(sql.SQL("company ILIKE %s"))
        params.append(_contains(company))
    if skill:
        conditions.append(
            sql.SQL("EXISTS (SELECT 1 FROM unnest(must_skills || nice_skills) s WHERE s ILIKE %s)")
        )
        params.append(_escape(skill))  # whole skill name, case-insensitive
    if place:
        conditions.append(
            sql.SQL("EXISTS (SELECT 1 FROM unnest(places || states) p WHERE p ILIKE %s)")
        )
        params.append(_contains(place))
    for column, value in (("job_kind", job_kind), ("topic", topic), ("remote", remote)):
        if value:
            conditions.append(sql.SQL("{} = %s").format(sql.Identifier(column)))
            params.append(value)
    where = sql.SQL(" AND ").join(conditions) if conditions else sql.SQL("true")
    query = sql.SQL(
        "SELECT {} FROM agent.jobs WHERE {} ORDER BY first_seen_at DESC, job_id DESC LIMIT %s"
    ).format(_SUMMARY_COLUMNS, where)
    rows = conn.execute(query, [*params, _limit(limit)]).fetchall()
    return [_summary(r) for r in rows]


def job(conn: Conn, job_id: int) -> JobDetail:
    """One posting with requirements and description. Raises LookupError if it does not exist."""
    row = conn.execute(
        sql.SQL(
            "SELECT {}, posted_at, remote, language, duration_months_min, duration_months_max, "
            "must_skills, nice_skills, enriched, coalesce(t.description, '') AS description "
            "FROM agent.jobs LEFT JOIN agent.job_texts t USING (job_id) WHERE job_id = %s"
        ).format(_SUMMARY_COLUMNS),
        (job_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"No posting with id {job_id}.")
    text = html_to_text(row["description"])
    row["description_truncated"] = len(text) > MAX_DESCRIPTION_CHARS
    row["description"] = text[:MAX_DESCRIPTION_CHARS]
    return JobDetail.model_validate(row)


def new_jobs_since(conn: Conn, since: datetime, limit: int = 50) -> NewJobs:
    """Postings first seen and postings closed since `since`."""
    new = conn.execute(
        sql.SQL(
            "SELECT {} FROM agent.jobs WHERE first_seen_at >= %s "
            "ORDER BY first_seen_at DESC, job_id DESC LIMIT %s"
        ).format(_SUMMARY_COLUMNS),
        (since, _limit(limit)),
    ).fetchall()
    closed = conn.execute(
        sql.SQL(
            "SELECT {} FROM agent.jobs WHERE closed_at >= %s "
            "ORDER BY closed_at DESC, job_id DESC LIMIT %s"
        ).format(_SUMMARY_COLUMNS),
        (since, _limit(limit)),
    ).fetchall()
    return NewJobs(
        since=since.date(), new=[_summary(r) for r in new], closed=[_summary(r) for r in closed]
    )


def skill_trends(
    conn: Conn, *, job_kind: JobKind | None = None, topic: Topic | None = None, limit: int = 25
) -> SkillTrends:
    """How many open, enriched postings ask for each skill (as must-have or nice-to-have)."""
    scope = sql.SQL(
        "SELECT job_id, must_skills, nice_skills FROM agent.jobs "
        "WHERE closed_at IS NULL AND enriched "
        "AND (%(kind)s::text IS NULL OR job_kind = %(kind)s) "
        "AND (%(topic)s::text IS NULL OR topic = %(topic)s)"
    )
    params = {"kind": job_kind, "topic": topic, "limit": _limit(limit)}
    total_row = conn.execute(
        sql.SQL("SELECT count(*) AS n FROM ({}) scope").format(scope), params
    ).fetchone()
    total = int(total_row["n"]) if total_row else 0
    rows = conn.execute(
        sql.SQL(
            "SELECT skill, count(*) AS jobs, count(*) FILTER (WHERE kind = 'must') AS must, "
            "count(*) FILTER (WHERE kind = 'nice') AS nice "
            "FROM ({}) scope, LATERAL ("
            "  SELECT unnest(must_skills) AS skill, 'must' AS kind "
            "  UNION ALL SELECT unnest(nice_skills), 'nice') s "
            "GROUP BY skill ORDER BY jobs DESC, skill LIMIT %(limit)s"
        ).format(scope),
        params,
    ).fetchall()
    skills = [
        SkillCount(
            skill=r["skill"],
            jobs=r["jobs"],
            must=r["must"],
            nice=r["nice"],
            share_percent=round(100 * r["jobs"] / total) if total else 0,
        )
        for r in rows
    ]
    return SkillTrends(open_enriched_jobs=total, skills=skills)


def companies(conn: Conn) -> list[CompanyCount]:
    """Watched companies with their number of open postings."""
    rows = conn.execute(
        "SELECT company, count(*) FILTER (WHERE closed_at IS NULL) AS open_jobs, "
        "max(first_seen_at)::date AS newest_posting "
        "FROM agent.jobs GROUP BY company ORDER BY open_jobs DESC, company"
    ).fetchall()
    return [CompanyCount.model_validate(r) for r in rows]
