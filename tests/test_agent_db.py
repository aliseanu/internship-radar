"""MCP server and agent queries against PostgreSQL with a few invented postings."""

from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from mcp.client import Client

from radar.agent import queries
from radar.agent.server import build_server

pytestmark = pytest.mark.db

NOW = datetime.now(UTC)


@pytest.fixture
def agent_url(db_url: str) -> str:
    """Two companies, three postings (one closed), enrichments with skills and descriptions."""
    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO companies (slug, name, source_type) VALUES "
            "('nordlicht', 'Nordlicht Analytics GmbH', 'greenhouse'), "
            "('rheinlabs', 'Rheinlabs AG', 'workday')"
        )
        conn.execute(
            "INSERT INTO skills (canonical_name, category) VALUES "
            "('Python', 'language'), ('SQL', 'data'), ('Kubernetes', 'cloud')"
        )
        jobs = [
            # company slug, title, city, state, days ago, closed, kind, topic, must, nice
            ("nordlicht", "Praktikum Data Engineering", "Köln", "Nordrhein-Westfalen", 2, False,
             "internship", "data", ["Python", "SQL"], []),
            ("rheinlabs", "Werkstudent Cloud_Ops 100%", "München", "Bayern", 20, False,
             "working_student", "cloud", ["Kubernetes"], ["Python"]),
            ("rheinlabs", "Praktikum AI Engineering", "Köln", "Nordrhein-Westfalen", 40, True,
             "internship", "ai", ["Python"], []),
        ]  # fmt: skip
        for i, (slug, title, city, state, days, closed, kind, topic, must, nice) in enumerate(jobs):
            seen = NOW - timedelta(days=days)
            job_id = conn.execute(
                "INSERT INTO jobs (company_id, external_id, title, url, first_seen_at, "
                "last_seen_at, closed_at) SELECT id, %s, %s, %s, %s, %s, %s FROM companies "
                "WHERE slug = %s RETURNING id",
                (f"x{i}", title, f"https://example.com/{i}", seen, NOW,
                 NOW - timedelta(days=1) if closed else None, slug),
            ).fetchone()[0]  # type: ignore[index]  # fmt: skip
            conn.execute(
                "INSERT INTO job_locations (job_id, raw, city, state, country) "
                "VALUES (%s, %s, %s, %s, 'DE')",
                (job_id, city, city, state),
            )
            conn.execute(
                "INSERT INTO job_versions (job_id, fetched_at, description_raw, description_hash) "
                "VALUES (%s, %s, %s, 'h')",
                (job_id, seen, f"<p>Posting {i}</p><ul><li>Python</li></ul>"),
            )
            enrichment = conn.execute(
                "INSERT INTO job_enrichment (job_id, description_hash, model, prompt_version, "
                "job_kind, topic, raw_json) VALUES (%s, 'h', 'test', 1, %s, %s, '{}') RETURNING id",
                (job_id, kind, topic),
            ).fetchone()[0]  # type: ignore[index]
            for requirement, names in (("must", must), ("nice", nice)):
                conn.execute(
                    "INSERT INTO job_skills (enrichment_id, skill_id, requirement) "
                    "SELECT %s, id, %s FROM skills WHERE canonical_name = ANY(%s)",
                    (enrichment, requirement, names),
                )
    return db_url


def titles(rows: list[Any]) -> list[str]:
    return [r.title for r in rows]


def test_search_filters_and_hides_closed_postings(agent_url: str) -> None:
    with queries.agent_connection(agent_url) as conn:
        assert titles(queries.search_jobs(conn)) == [
            "Praktikum Data Engineering",
            "Werkstudent Cloud_Ops 100%",
        ]
        assert len(queries.search_jobs(conn, include_closed=True)) == 3
        assert titles(queries.search_jobs(conn, place="bayern")) == ["Werkstudent Cloud_Ops 100%"]
        assert titles(queries.search_jobs(conn, skill="sql")) == ["Praktikum Data Engineering"]
        assert len(queries.search_jobs(conn, skill="Pyth")) == 0  # whole skill names only
        assert titles(queries.search_jobs(conn, job_kind="working_student", topic="cloud")) == [
            "Werkstudent Cloud_Ops 100%"
        ]
        # Wildcards in the search text are taken literally.
        assert titles(queries.search_jobs(conn, text="100%")) == ["Werkstudent Cloud_Ops 100%"]
        assert queries.search_jobs(conn, text="_") == queries.search_jobs(conn, text="Cloud_")
        assert len(queries.search_jobs(conn, company="rheinlabs", limit=1)) == 1


def test_job_details_new_postings_trends_and_companies(agent_url: str) -> None:
    with queries.agent_connection(agent_url) as conn:
        first = queries.search_jobs(conn, text="Data")[0]
        detail = queries.job(conn, first.job_id)
        assert detail.must_skills == ["Python", "SQL"]
        assert detail.places == ["Köln"]
        assert detail.description.startswith("Posting 0")
        assert "<p>" not in detail.description
        assert not detail.description_truncated
        with pytest.raises(LookupError):
            queries.job(conn, 999_999)

        recent = queries.new_jobs_since(conn, NOW - timedelta(days=7))
        assert titles(recent.new) == ["Praktikum Data Engineering"]
        assert titles(recent.closed) == ["Praktikum AI Engineering"]

        trends = queries.skill_trends(conn)
        assert trends.open_enriched_jobs == 2
        assert [(s.skill, s.jobs, s.must, s.nice, s.share_percent) for s in trends.skills] == [
            ("Python", 2, 1, 1, 100),
            ("Kubernetes", 1, 1, 0, 50),
            ("SQL", 1, 1, 0, 50),
        ]
        assert queries.skill_trends(conn, topic="data").open_enriched_jobs == 1

        assert [(c.company, c.open_jobs) for c in queries.companies(conn)] == [
            ("Nordlicht Analytics GmbH", 1),
            ("Rheinlabs AG", 1),
        ]


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT * FROM applications",
        "SELECT * FROM mail_messages",
        "SELECT * FROM application_events",
        "SELECT * FROM profile_matches",
        "SELECT * FROM jobs",
        "UPDATE jobs SET title = 'x'",
        "CREATE TABLE agent.notes (id int)",
    ],
)
def test_agent_role_reaches_only_the_agent_views(agent_url: str, statement: str) -> None:
    with (
        queries.agent_connection(agent_url) as conn,
        pytest.raises(
            (psycopg.errors.InsufficientPrivilege, psycopg.errors.ReadOnlySqlTransaction)
        ),
    ):
        conn.execute(statement)


@pytest.mark.anyio
async def test_mcp_tools_over_the_protocol(agent_url: str) -> None:
    async with Client(build_server(agent_url)) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == {
            "search_jobs",
            "get_job",
            "new_jobs_since",
            "skill_trends",
            "list_companies",
        }
        assert all(t.annotations and t.annotations.read_only_hint for t in tools.values())

        found = await client.call_tool("search_jobs", {"place": "Köln"})
        assert not found.is_error
        rows = found.structured_content["result"]
        assert [r["title"] for r in rows] == ["Praktikum Data Engineering"]

        detail = await client.call_tool("get_job", {"job_id": rows[0]["job_id"]})
        assert detail.structured_content["must_skills"] == ["Python", "SQL"]

        missing = await client.call_tool("get_job", {"job_id": 999_999})
        assert missing.is_error

        too_many = await client.call_tool("search_jobs", {"limit": 1000})
        assert too_many.is_error


@pytest.mark.anyio
async def test_mcp_tools_explain_expected_failures(agent_url: str, db_url: str) -> None:
    async with Client(build_server(agent_url)) as client:
        missing = await client.call_tool("get_job", {"job_id": 999_999})
        assert "No posting with id 999999" in missing.content[0].text  # type: ignore[union-attr]

    unreachable = "postgresql://radar:radar@127.0.0.1:1/radar?connect_timeout=2"
    async with Client(build_server(unreachable)) as client:
        result = await client.call_tool("list_companies", {})
        assert result.is_error
        assert "Docker Desktop" in result.content[0].text  # type: ignore[union-attr]

    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute("DROP SCHEMA agent CASCADE")
    async with Client(build_server(db_url)) as client:
        result = await client.call_tool("list_companies", {})
        assert "radar migrate" in result.content[0].text  # type: ignore[union-attr]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
