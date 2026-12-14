"""The fetch stage end to end, with fake adapters instead of HTTP."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest

from radar.config import CompanyConfig
from radar.http import PoliteClient, SourceBlockedError
from radar.models import JobPosting
from radar.pipeline import fetch as fetch_module
from radar.pipeline.fetch import TooSoonError, run_fetch
from radar.sources.base import SourceAdapter

pytestmark = pytest.mark.db

T0 = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)


def company(slug: str, active: bool = True) -> CompanyConfig:
    data: dict[str, Any] = {
        "slug": slug,
        "name": slug.title(),
        "active": active,
        "source": {"source_type": "greenhouse", "board_token": slug},
    }
    if not active:
        data["excluded_reason"] = "terms prohibit scraping"
    return CompanyConfig.model_validate(data)


def posting(external_id: str) -> JobPosting:
    return JobPosting(
        external_id=external_id,
        title="Werkstudent Data",
        url=f"https://example.com/{external_id}",
        locations=("Berlin, Germany",),
        description_html="<p>text</p>",
    )


class FakeSource:
    """Programmable replacement for adapter_for(): postings or an exception per company."""

    def __init__(self) -> None:
        self.behaviour: dict[str, list[JobPosting] | Exception] = {}

    def __call__(self, company: CompanyConfig, client: PoliteClient) -> SourceAdapter:
        behaviour = self.behaviour[company.slug]

        class _Adapter(SourceAdapter):
            source_type = "greenhouse"

            def fetch(self) -> Iterator[JobPosting]:
                if isinstance(behaviour, Exception):
                    raise behaviour
                yield from behaviour

        return _Adapter(company, client)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeSource:
    source = FakeSource()
    monkeypatch.setattr(fetch_module, "adapter_for", source)
    return source


@pytest.fixture
def client() -> PoliteClient:
    return PoliteClient("test", 0.5, sleep=lambda _: None)


def open_jobs(db_url: str) -> set[str]:
    with psycopg.connect(db_url) as conn:
        rows = conn.execute("SELECT external_id FROM jobs WHERE closed_at IS NULL").fetchall()
    return {r[0] for r in rows}


def test_failed_source_does_not_close_its_jobs(
    db_url: str, fake: FakeSource, client: PoliteClient
) -> None:
    companies = [company("a"), company("b"), company("nvidia", active=False)]
    fake.behaviour = {"a": [posting("a1"), posting("a2")], "b": [posting("b1")]}
    first = run_fetch(db_url, companies, client, now=lambda: T0)
    assert first.status == "ok"
    assert [o.status for o in first.outcomes] == ["ok", "ok", "skipped_inactive"]

    # Day 2: source "a" breaks halfway, "b" works and dropped nothing.
    fake.behaviour = {"a": RuntimeError("unexpected JSON"), "b": [posting("b1")]}
    second = run_fetch(db_url, companies, client, now=lambda: T0 + timedelta(days=1))
    assert second.status == "partial"
    assert open_jobs(db_url) == {"a1", "a2", "b1"}  # nothing of "a" was closed

    with psycopg.connect(db_url) as conn:
        rows = conn.execute(
            "SELECT c.slug, rs.status, rs.error FROM run_sources rs "
            "JOIN companies c ON c.id = rs.company_id WHERE rs.run_id = %s ORDER BY c.slug",
            (second.run_id,),
        ).fetchall()
    assert [(r[0], r[1]) for r in rows] == [
        ("a", "failed"),
        ("b", "ok"),
        ("nvidia", "skipped_inactive"),
    ]
    assert "unexpected JSON" in rows[0][2]


def test_blocked_source_is_recorded(db_url: str, fake: FakeSource, client: PoliteClient) -> None:
    fake.behaviour = {"a": SourceBlockedError("HTTP 403")}
    summary = run_fetch(db_url, [company("a")], client, now=lambda: T0)
    assert summary.status == "failed"
    assert summary.outcomes[0].status == "blocked"


def test_only_one_run_per_day(db_url: str, fake: FakeSource, client: PoliteClient) -> None:
    fake.behaviour = {"a": [posting("a1")]}
    run_fetch(db_url, [company("a")], client, now=lambda: T0)
    with pytest.raises(TooSoonError):
        run_fetch(db_url, [company("a")], client, now=lambda: T0 + timedelta(hours=5))
    run_fetch(db_url, [company("a")], client, now=lambda: T0 + timedelta(hours=5), force=True)
    # 20 hours after the last successful (forced) run the limit is over again.
    run_fetch(db_url, [company("a")], client, now=lambda: T0 + timedelta(hours=25))


def test_disappeared_posting_is_closed_on_next_successful_run(
    db_url: str, fake: FakeSource, client: PoliteClient
) -> None:
    fake.behaviour = {"a": [posting("a1"), posting("a2")]}
    run_fetch(db_url, [company("a")], client, now=lambda: T0)
    fake.behaviour = {"a": [posting("a1")]}
    summary = run_fetch(db_url, [company("a")], client, now=lambda: T0 + timedelta(days=1))
    assert summary.outcomes[0].result.closed == 1
    assert open_jobs(db_url) == {"a1"}
