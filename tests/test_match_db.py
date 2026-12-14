"""The match stage against a real database."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest

from radar.config import CompanyConfig
from radar.db import enrichment as enrich_db
from radar.db import repository as repo
from radar.llm.schema import Extraction
from radar.models import JobPosting
from radar.pipeline.match import run_match
from radar.profile import Profile, load_profile
from radar.skills import Taxonomy, load_taxonomy

pytestmark = pytest.mark.db

NOW = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def taxonomy() -> Taxonomy:
    return load_taxonomy()


@pytest.fixture
def profile(tmp_path: Path, taxonomy: Taxonomy) -> Profile:
    path = tmp_path / "p.yaml"
    path.write_text(
        "id: test\nwishes:\n  topics: [data]\n  locations: [Köln]\n"
        "skills:\n  have: [Python, SQL, German]\n",
        encoding="utf-8",
    )
    return load_profile(path, taxonomy)


def answer(topic: str, must: list[str]) -> dict[str, Any]:
    return {
        "job_kind": "internship", "topic": topic, "start_date": "", "start_asap": True,
        "duration_months_min": 6, "duration_months_max": 6, "deadline": "", "language": "de",
        "remote": "hybrid", "skills_must": must, "skills_nice": [],
    }  # fmt: skip


def seed(db_url: str, taxonomy: Taxonomy, jobs: list[tuple[str, str, dict[str, Any]]]) -> None:
    company = CompanyConfig.model_validate(
        {
            "slug": "acme",
            "name": "ACME",
            "source": {"source_type": "greenhouse", "board_token": "a"},
        }
    )
    postings = [
        JobPosting(
            external_id=ext,
            title=title,
            url=f"https://example.com/{ext}",
            locations=("Köln, Germany",),
            description_html=f"<p>{title}</p>",
        )
        for ext, title, _ in jobs
    ]
    with psycopg.connect(db_url, autocommit=True) as conn, conn.transaction():
        company_id = repo.sync_companies(conn, [company])["acme"]
        repo.persist_company_postings(conn, company_id, postings, NOW)
        skill_ids = enrich_db.sync_skills(conn, taxonomy)
        for ext, _, raw in jobs:
            row = conn.execute(
                "SELECT id, current_hash FROM jobs WHERE external_id = %s", (ext,)
            ).fetchone()
            assert row is not None
            enrich_db.save_enrichment(
                conn,
                job_id=row[0],
                description_hash=row[1],
                model="fake",
                prompt_version=1,
                extraction=Extraction.model_validate(raw),
                raw_json=raw,
                taxonomy=taxonomy,
                skill_ids=skill_ids,
                extracted_at=NOW,
            )


def test_matches_are_stored_and_ranked(db_url: str, taxonomy: Taxonomy, profile: Profile) -> None:
    seed(
        db_url,
        taxonomy,
        [
            ("1", "Praktikum Data", answer("data", ["Python", "SQL", "German"])),
            ("2", "Praktikum Hardware", answer("hardware", ["VHDL"])),
            ("3", "Praktikum Data Engineering", answer("data", ["Python", "Kafka"])),
            ("4", "Gruppenpraktikum IT", answer("data", ["Python"])),  # outside focus
        ],
    )
    summary = run_match(db_url, profile, taxonomy.categories, now=lambda: NOW)

    assert summary.outside_focus == 1
    assert [r.title for r in summary.ranked()] == [
        "Praktikum Data",  # fits, 100 %
        "Praktikum Data Engineering",  # fits, 50 %
        "Praktikum Hardware",  # topic does not fit
    ]
    with psycopg.connect(db_url) as conn:
        rows = conn.execute(
            "SELECT j.title, m.rating, m.score, m.fits_wishes, m.missing_must, m.wish_violations "
            "FROM profile_matches m JOIN jobs j ON j.id = m.job_id ORDER BY j.external_id"
        ).fetchall()
    assert rows[0][1:5] == ("strong", 1.0, True, [])
    assert rows[1][3] is False and "topic is hardware" in rows[1][5][0]
    assert rows[2][1:5] == ("partial", 0.5, True, ["Kafka"])


def test_rerun_replaces_previous_results(db_url: str, taxonomy: Taxonomy, profile: Profile) -> None:
    seed(db_url, taxonomy, [("1", "Praktikum Data", answer("data", ["Python"]))])
    run_match(db_url, profile, taxonomy.categories, now=lambda: NOW)
    run_match(db_url, profile, taxonomy.categories, now=lambda: NOW)
    with psycopg.connect(db_url) as conn:
        count = conn.execute("SELECT count(*) FROM profile_matches").fetchone()
        runs = conn.execute("SELECT count(*) FROM runs WHERE command = 'match'").fetchone()
    assert count is not None and count[0] == 1
    assert runs is not None and runs[0] == 2
