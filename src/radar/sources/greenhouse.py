"""Greenhouse Job Board API (public, documented).

One request returns all published jobs of a board including descriptions (``content=true``):
``GET https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true``
"""

import html
from collections.abc import Iterator
from datetime import date, datetime
from typing import Any

from radar.config import GreenhouseConfig
from radar.filters import is_relevant_title
from radar.locations import is_in_germany
from radar.models import JobPosting
from radar.sources.base import SourceAdapter

API_BASE = "https://boards-api.greenhouse.io/v1/boards"


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).date()
    except ValueError:
        return None


def _locations(job: dict[str, Any]) -> tuple[str, ...]:
    names: list[str] = []
    if (job.get("location") or {}).get("name"):
        names.append(job["location"]["name"])
    for office in job.get("offices") or []:
        for candidate in (office.get("location"), office.get("name")):
            if candidate and candidate not in names:
                names.append(candidate)
    return tuple(names)


class GreenhouseAdapter(SourceAdapter):
    source_type = "greenhouse"

    def fetch(self) -> Iterator[JobPosting]:
        source = self.source_config(GreenhouseConfig)
        data = self.client.get_json(
            f"{API_BASE}/{source.board_token}/jobs", params={"content": "true"}
        )
        for job in data.get("jobs", []):
            title = (job.get("title") or "").strip()
            locations = _locations(job)
            if not is_relevant_title(title) or not is_in_germany(locations):
                continue
            yield JobPosting(
                external_id=str(job["id"]),
                title=title,
                url=job["absolute_url"],
                locations=locations,
                # Greenhouse returns the HTML entity-escaped ("&lt;p&gt;").
                description_html=html.unescape(job.get("content") or ""),
                posted_at=_parse_date(job.get("first_published") or job.get("updated_at")),
                deadline=_parse_date(job.get("application_deadline")),
            )
