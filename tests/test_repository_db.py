"""History tracking: new, changed, unchanged, closed and re-opened postings."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

import psycopg
import pytest

from radar.config import CompanyConfig
from radar.db import repository as repo
from radar.models import JobPosting

pytestmark = pytest.mark.db

DAY1 = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)
DAY2 = DAY1 + timedelta(days=1)
DAY3 = DAY1 + timedelta(days=2)


def posting(external_id: str, description: str = "<p>Python and SQL</p>", **kw: Any) -> JobPosting:
    return JobPosting(
        external_id=external_id,
        title=kw.pop("title", f"Praktikum {external_id}"),
        url=f"https://example.com/{external_id}",
        locations=kw.pop("locations", ("Köln, Germany",)),
        description_html=description,
        **kw,
    )


@pytest.fixture
def conn(db_url: str) -> Any:
    with psycopg.connect(db_url, autocommit=True) as connection:
        yield connection


@pytest.fixture
def company_id(conn: psycopg.Connection[Any]) -> int:
    company = CompanyConfig.model_validate(
        {
            "slug": "acme",
            "name": "ACME",
            "source": {"source_type": "greenhouse", "board_token": "a"},
        }
    )
    return repo.sync_companies(conn, [company])["acme"]


def job(conn: psycopg.Connection[Any], external_id: str) -> tuple[Any, ...]:
    row = conn.execute(
        "SELECT first_seen_at, last_seen_at, closed_at, "
        "(SELECT count(*) FROM job_versions v WHERE v.job_id = j.id) "
        "FROM jobs j WHERE external_id = %s",
        (external_id,),
    ).fetchone()
    assert row is not None
    return tuple(row)


def test_first_run_inserts_jobs_versions_and_locations(
    conn: psycopg.Connection[Any], company_id: int
) -> None:
    result = repo.persist_company_postings(
        conn, company_id, [posting("1", deadline=date(2027, 1, 31)), posting("2")], DAY1
    )
    assert result == repo.PersistResult(found=2, new=2)
    assert job(conn, "1") == (DAY1, DAY1, None, 1)
    city, state = conn.execute("SELECT city, state FROM job_locations LIMIT 1").fetchone()  # type: ignore[misc]
    assert (city, state) == ("Köln", "Nordrhein-Westfalen")
    assert conn.execute("SELECT deadline FROM jobs WHERE external_id='1'").fetchone() == (
        date(2027, 1, 31),
    )


def test_unchanged_text_creates_no_new_version(
    conn: psycopg.Connection[Any], company_id: int
) -> None:
    repo.persist_company_postings(conn, company_id, [posting("1")], DAY1)
    # Only whitespace/markup differs -> same normalised text -> same hash.
    result = repo.persist_company_postings(
        conn, company_id, [posting("1", "<div>Python   and SQL</div>")], DAY2
    )
    assert result == repo.PersistResult(found=1)
    assert job(conn, "1") == (DAY1, DAY2, None, 1)


def test_changed_text_creates_version(conn: psycopg.Connection[Any], company_id: int) -> None:
    repo.persist_company_postings(conn, company_id, [posting("1")], DAY1)
    result = repo.persist_company_postings(
        conn, company_id, [posting("1", "<p>Python, SQL and Docker</p>")], DAY2
    )
    assert result.changed == 1
    assert job(conn, "1")[3] == 2


def test_missing_posting_is_closed_and_can_reopen(
    conn: psycopg.Connection[Any], company_id: int
) -> None:
    repo.persist_company_postings(conn, company_id, [posting("1"), posting("2")], DAY1)

    result = repo.persist_company_postings(conn, company_id, [posting("1")], DAY2)
    assert result.closed == 1
    assert job(conn, "2")[2] == DAY2  # closed_at

    result = repo.persist_company_postings(conn, company_id, [posting("1"), posting("2")], DAY3)
    assert result.reopened == 1
    assert job(conn, "2")[2] is None


def test_closing_only_affects_the_same_company(conn: psycopg.Connection[Any]) -> None:
    companies = [
        CompanyConfig.model_validate(
            {"slug": s, "name": s, "source": {"source_type": "greenhouse", "board_token": s}}
        )
        for s in ("a", "b")
    ]
    ids = repo.sync_companies(conn, companies)
    repo.persist_company_postings(conn, ids["a"], [posting("1")], DAY1)
    repo.persist_company_postings(conn, ids["b"], [posting("9")], DAY2)
    assert job(conn, "1")[2] is None


def test_sync_companies_deactivates_removed(conn: psycopg.Connection[Any]) -> None:
    def company(slug: str) -> CompanyConfig:
        return CompanyConfig.model_validate(
            {
                "slug": slug,
                "name": slug,
                "source": {"source_type": "greenhouse", "board_token": slug},
            }
        )

    repo.sync_companies(conn, [company("a"), company("b")])
    repo.sync_companies(conn, [company("a")])
    rows = dict(conn.execute("SELECT slug, active FROM companies").fetchall())
    assert rows == {"a": True, "b": False}
