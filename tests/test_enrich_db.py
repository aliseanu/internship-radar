"""The enrich stage against a real database, with a fake LLM provider."""

from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest

from radar.config import CompanyConfig
from radar.db import repository as repo
from radar.llm.base import LLMError, LLMProvider, LLMRateLimitError
from radar.models import JobPosting
from radar.pipeline.enrich import run_enrich
from radar.skills import Taxonomy, load_taxonomy

pytestmark = pytest.mark.db

DAY1 = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)


def good_answer(**overrides: Any) -> dict[str, Any]:
    answer: dict[str, Any] = {
        "job_kind": "internship",
        "topic": "data",
        "start_date": "2027-02",
        "start_asap": False,
        "duration_months_min": 6,
        "duration_months_max": 6,
        "deadline": "",
        "language": "de",
        "remote": "hybrid",
        "skills_must": ["Python/SQL", "Deutsch"],
        "skills_nice": ["Postgres", "SQL", "Underwater Hockey"],
    }
    answer.update(overrides)
    return answer


class FakeProvider(LLMProvider):
    def __init__(self, answers: list[dict[str, Any] | Exception]) -> None:
        super().__init__(timeout_seconds=1, min_interval_seconds=0)
        self.model_id = "fake:model"
        self.answers = answers
        self.prompts: list[str] = []

    def extract_json(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        self.prompts.append(user)
        self.request_count += 1
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def _complete(self, system: str, user: str, schema: dict[str, Any]) -> str:
        raise NotImplementedError


@pytest.fixture(scope="module")
def taxonomy() -> Taxonomy:
    return load_taxonomy()


def seed(db_url: str, *descriptions: str, seen_at: datetime = DAY1) -> None:
    company = CompanyConfig.model_validate(
        {
            "slug": "acme",
            "name": "ACME",
            "source": {"source_type": "greenhouse", "board_token": "a"},
        }
    )
    postings = [
        JobPosting(
            external_id=f"J{i}",
            title=f"Praktikum Data {i}",
            url=f"https://example.com/{i}",
            locations=("Köln, Germany",),
            description_html=text,
        )
        for i, text in enumerate(descriptions)
    ]
    with psycopg.connect(db_url, autocommit=True) as conn, conn.transaction():
        company_id = repo.sync_companies(conn, [company])["acme"]
        repo.persist_company_postings(conn, company_id, postings, seen_at)


def enrich(db_url: str, provider: FakeProvider, taxonomy: Taxonomy, limit: int = 10) -> Any:
    return run_enrich(db_url, provider, taxonomy, limit=limit, max_chars=5000, now=lambda: DAY1)


def test_enrichment_is_stored_with_normalized_skills(db_url: str, taxonomy: Taxonomy) -> None:
    seed(db_url, "<p>Du kannst Python und SQL.</p>")
    provider = FakeProvider([good_answer()])
    summary = enrich(db_url, provider, taxonomy)

    assert (summary.status, summary.pending_before, summary.enriched) == ("ok", 1, 1)
    assert "Du kannst Python und SQL." in provider.prompts[0]
    with psycopg.connect(db_url) as conn:
        row = conn.execute(
            "SELECT job_kind, topic, start_date, duration_months_min, model, prompt_version "
            "FROM job_enrichment"
        ).fetchone()
        assert row is not None
        assert row[:4] == ("internship", "data", datetime(2027, 2, 1).date(), 6)
        assert row[4:] == ("fake:model", 1)
        skills: dict[str, str] = dict(
            conn.execute(
                "SELECT s.canonical_name, js.requirement FROM job_skills js "
                "JOIN skills s ON s.id = js.skill_id"
            ).fetchall()
        )
        # "Python/SQL" split; "SQL" listed as must and nice -> must; Postgres -> PostgreSQL.
        assert skills == {
            "Python": "must",
            "SQL": "must",
            "German": "must",
            "PostgreSQL": "nice",
        }
        unmapped = conn.execute("SELECT raw_name, occurrences FROM unmapped_skills").fetchall()
        assert unmapped == [("underwater hockey", 1)]


def test_unchanged_text_is_not_sent_again(db_url: str, taxonomy: Taxonomy) -> None:
    seed(db_url, "<p>Text A</p>")
    enrich(db_url, FakeProvider([good_answer()]), taxonomy)

    seed(db_url, "<p>Text A</p>", seen_at=DAY1 + timedelta(days=1))  # same text next day
    second = FakeProvider([good_answer()])
    summary = enrich(db_url, second, taxonomy)
    assert (summary.pending_before, summary.enriched, second.request_count) == (0, 0, 0)

    seed(db_url, "<p>Text B - changed</p>", seen_at=DAY1 + timedelta(days=2))
    third = FakeProvider([good_answer()])
    assert enrich(db_url, third, taxonomy).enriched == 1


def test_invalid_answer_is_skipped_and_counted(db_url: str, taxonomy: Taxonomy) -> None:
    seed(db_url, "<p>one</p>", "<p>two</p>")
    provider = FakeProvider([good_answer(job_kind="freelance"), good_answer()])
    summary = enrich(db_url, provider, taxonomy)
    assert (summary.status, summary.enriched, summary.failed) == ("partial", 1, 1)


def test_rate_limit_stops_the_run(db_url: str, taxonomy: Taxonomy) -> None:
    seed(db_url, "<p>one</p>", "<p>two</p>", "<p>three</p>")
    provider = FakeProvider([good_answer(), LLMRateLimitError("429")])
    summary = enrich(db_url, provider, taxonomy)
    assert summary.enriched == 1
    assert summary.stopped_reason == "429"
    assert provider.request_count == 2  # did not try the third posting


def test_three_invalid_answers_in_a_row_stop_the_run(db_url: str, taxonomy: Taxonomy) -> None:
    seed(db_url, *[f"<p>{i}</p>" for i in range(5)])
    provider = FakeProvider([LLMError("garbage")])
    summary = enrich(db_url, provider, taxonomy)
    assert (summary.status, summary.failed, provider.request_count) == ("failed", 3, 3)


def test_limit_is_respected(db_url: str, taxonomy: Taxonomy) -> None:
    seed(db_url, "<p>a</p>", "<p>b</p>", "<p>c</p>")
    summary = enrich(db_url, FakeProvider([good_answer()]), taxonomy, limit=2)
    assert (summary.pending_before, summary.enriched) == (3, 2)
