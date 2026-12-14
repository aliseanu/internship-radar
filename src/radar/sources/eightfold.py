"""Eightfold career sites (Vodafone, Telekom, Microsoft, Infineon, ...).

Undocumented public endpoints used by the career sites themselves; ``/api/pcsx`` is explicitly
allowed in their robots.txt.

* Search:  ``GET https://{host}/api/pcsx/search?domain=..&query=..&location=Germany&start=0&num=10``
  -> ``data.count``, ``data.positions[]`` (``id``, ``name``, ``locations``,
  ``standardizedLocations`` such as ``"Düsseldorf, NRW, DE"``, ``postedTs``)
* Details: ``GET https://{host}/api/pcsx/position_details?position_id=..&domain=..&hl=de``
  -> ``data.jobDescription`` (HTML)

The detail response also contains employee/recruiter widgets; only posting fields are kept.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

from radar.config import EightfoldConfig
from radar.filters import is_relevant_title
from radar.locations import is_in_germany
from radar.models import JobPosting
from radar.sources.base import SourceAdapter


def _from_timestamp(value: Any) -> date | None:
    if not isinstance(value, int | float) or value <= 0:
        return None
    return datetime.fromtimestamp(value, tz=UTC).date()


def _locations(position: dict[str, Any]) -> tuple[str, ...]:
    # Standardised locations carry the federal state ("Dresden, SN, DE"); prefer them.
    values = position.get("standardizedLocations") or position.get("locations") or []
    return tuple(v for v in values if v)


class EightfoldAdapter(SourceAdapter):
    source_type = "eightfold"

    @property
    def _cfg(self) -> EightfoldConfig:
        return self.source_config(EightfoldConfig)

    def _search(self) -> Iterator[dict[str, Any]]:
        cfg = self._cfg
        url = f"https://{cfg.host}/api/pcsx/search"
        seen: set[str] = set()
        for query in cfg.queries:
            for page in range(cfg.max_pages_per_query):
                params = {
                    "domain": cfg.domain,
                    "query": query,
                    "location": cfg.location,
                    "start": page * cfg.page_size,
                    "num": cfg.page_size,
                }
                data = self.client.get_json(url, params=params).get("data") or {}
                positions = data.get("positions") or []
                for position in positions:
                    key = str(position.get("id"))
                    if key not in seen:
                        seen.add(key)
                        yield position
                if not positions or (page + 1) * cfg.page_size >= int(data.get("count") or 0):
                    break

    def _description(self, position_id: str) -> str:
        cfg = self._cfg
        data = self.client.get_json(
            f"https://{cfg.host}/api/pcsx/position_details",
            params={"position_id": position_id, "domain": cfg.domain, "hl": "de"},
        )
        return str((data.get("data") or {}).get("jobDescription") or "")

    def fetch(self) -> Iterator[JobPosting]:
        cfg = self._cfg
        for position in self._search():
            title = (position.get("name") or "").strip()
            locations = _locations(position)
            if not is_relevant_title(title) or not is_in_germany(locations):
                continue
            position_id = str(position["id"])
            yield JobPosting(
                external_id=position_id,
                title=title,
                url=f"https://{cfg.host}/careers/job/{position_id}",
                locations=locations,
                description_html=self._description(position_id),
                posted_at=_from_timestamp(position.get("postedTs")),
                employment_type_raw=position.get("workLocationOption"),
            )
