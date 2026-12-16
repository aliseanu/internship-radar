"""Adapters against recorded (trimmed) responses; respx blocks every live request."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import respx
from respx import MockRouter

from radar.config import CompanyConfig
from radar.http import PoliteClient
from radar.sources import adapter_for

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def company(source: dict[str, Any]) -> CompanyConfig:
    return CompanyConfig.model_validate({"slug": "acme", "name": "ACME", "source": source})


@pytest.fixture
def client() -> PoliteClient:
    return PoliteClient("InternshipRadar/test", delay_seconds=0.5, sleep=lambda _: None)


def test_greenhouse(client: PoliteClient, respx_mock: MockRouter) -> None:
    respx_mock.get("https://boards-api.greenhouse.io/robots.txt").respond(
        text="User-agent: *\nDisallow: /embed/\n"
    )
    respx_mock.get(
        "https://boards-api.greenhouse.io/v1/boards/acme/jobs", params={"content": "true"}
    ).respond(json=fixture("greenhouse/jobs.json"))

    postings = adapter_for(
        company({"source_type": "greenhouse", "board_token": "acme"}), client
    ).fetch_all()

    # Of three jobs: the manager role (title) and the US internship (location) are filtered out.
    [posting] = postings
    assert posting.title.startswith("Praktikant*in - Data Science")
    assert posting.external_id == "4613422101"
    assert posting.deadline == date(2027, 1, 31)
    assert posting.posted_at == date(2025, 7, 2)
    assert posting.description_html.startswith("<p>Shortened")  # entity-escaping undone
    assert "Köln" in posting.locations[0]


def test_eightfold_paginates_filters_and_fetches_details(
    client: PoliteClient, respx_mock: MockRouter
) -> None:
    host = "https://jobs.example.com"
    respx_mock.get(f"{host}/robots.txt").respond(
        text="User-agent: *\nDisallow: /\nAllow: /api/pcsx\n"
    )
    search = respx_mock.get(f"{host}/api/pcsx/search").mock(
        side_effect=lambda request: respx.MockResponse(
            json=fixture(
                "eightfold/search_page1.json"
                if request.url.params["start"] == "0"
                else "eightfold/search_page2.json"
            )
        )
    )
    details = respx_mock.get(f"{host}/api/pcsx/position_details").respond(
        json=fixture("eightfold/position_details.json")
    )

    source = {
        "source_type": "eightfold",
        "host": "jobs.example.com",
        "domain": "example.com",
        "queries": ["intern"],
        "page_size": 2,
    }
    postings = adapter_for(company(source), client).fetch_all()

    assert search.call_count == 2  # count=3 with page size 2 -> two pages
    assert [p.title[:10] for p in postings] == ["Praktikant", "Praktikant"]
    assert details.call_count == 2  # details only for relevant postings, not for the manager
    first = postings[0]
    assert first.url == f"{host}/careers/job/{first.external_id}"
    assert first.locations[0].endswith(", DE")  # standardised location preferred
    assert first.posted_at is not None
    assert "Python" in first.description_html


def test_workday_checks_details_for_multi_location_postings(
    client: PoliteClient, respx_mock: MockRouter
) -> None:
    base = "https://acme.wd3.myworkdayjobs.com"
    api = f"{base}/wday/cxs/acme/Careers"
    respx_mock.get(f"{base}/robots.txt").respond(text="User-agent: *\nAllow: /Careers/\n")
    search = respx_mock.post(f"{api}/jobs").respond(json=fixture("workday/search.json"))
    us_detail = respx_mock.get(
        f"{api}/job/California---San-Francisco/Summer-2027-Intern---Software-Engineer_JR340771"
    ).respond(json=fixture("workday/detail_us_multi.json"))
    de_detail = respx_mock.get(
        f"{api}/job/Germany---Munich/Working-Student-Data-Engineering_JR999002"
    ).respond(json=fixture("workday/detail_de.json"))

    source = {
        "source_type": "workday",
        "tenant": "acme",
        "instance": "wd3",
        "site": "Careers",
        "queries": ["intern"],
    }
    postings = adapter_for(company(source), client).fetch_all()

    assert search.call_count == 1
    body = json.loads(search.calls[0].request.content)
    assert body == {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "intern"}
    # "8 Locations" needs a detail check (all US -> dropped); Paris is skipped without a
    # detail request; "Internal Communications" is filtered by title.
    assert us_detail.call_count == 1
    assert de_detail.call_count == 1
    [posting] = postings
    assert posting.external_id == "JR999002"
    assert posting.locations == ("Germany - Munich", "Germany - Berlin")
    assert posting.employment_type_raw == "Part time"
    assert posting.posted_at == date(2026, 12, 10)
