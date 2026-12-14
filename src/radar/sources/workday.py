"""Workday career sites (``*.myworkdayjobs.com``).

Undocumented public endpoints used by the career site itself:

* Search:  ``POST {base}/wday/cxs/{tenant}/{site}/jobs`` with
  ``{"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "intern"}``
  -> ``total``, ``jobPostings[]`` (``title``, ``locationsText``, ``externalPath``, ``postedOn``)
* Details: ``GET {base}/wday/cxs/{tenant}/{site}{externalPath}`` -> ``jobPostingInfo``

Pitfalls handled here:

* The search is fuzzy ("intern" also finds "internal"), so titles are filtered again locally.
* With several locations the search only says "5 Locations"; the real locations (``location`` +
  ``additionalLocations`` + ``country``) are taken from the details.
* ``jobPostingInfo.startDate`` is the date the *posting* started, not the internship start.
"""

import re
from collections.abc import Iterator
from datetime import date
from typing import Any

from radar.config import WorkdayConfig
from radar.filters import is_relevant_title
from radar.locations import is_in_germany
from radar.models import JobPosting
from radar.sources.base import SourceAdapter

_MULTI_LOCATION_RE = re.compile(r"^\d+\s+(locations|standorte)$", re.IGNORECASE)


def _parse_date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


class WorkdayAdapter(SourceAdapter):
    source_type = "workday"

    @property
    def _cfg(self) -> WorkdayConfig:
        return self.source_config(WorkdayConfig)

    def _api(self, path: str) -> str:
        cfg = self._cfg
        return f"{cfg.base_url}/wday/cxs/{cfg.tenant}/{cfg.site}{path}"

    def _search(self) -> Iterator[dict[str, Any]]:
        cfg = self._cfg
        seen: set[str] = set()
        for query in cfg.queries:
            for page in range(cfg.max_pages_per_query):
                body = {
                    "appliedFacets": {},
                    "limit": cfg.page_size,
                    "offset": page * cfg.page_size,
                    "searchText": query,
                }
                data = self.client.post_json(self._api("/jobs"), body)
                postings = data.get("jobPostings") or []
                for posting in postings:
                    path = posting.get("externalPath")
                    if path and path not in seen:
                        seen.add(path)
                        yield posting
                if not postings or (page + 1) * cfg.page_size >= int(data.get("total") or 0):
                    break

    @staticmethod
    def _may_be_in_germany(locations_text: str) -> bool:
        # Either the single location is German, or there are several and we must look closer.
        return bool(_MULTI_LOCATION_RE.match(locations_text.strip())) or is_in_germany(
            [locations_text]
        )

    def fetch(self) -> Iterator[JobPosting]:
        for posting in self._search():
            title = (posting.get("title") or "").strip()
            if not is_relevant_title(title):
                continue
            if not self._may_be_in_germany(posting.get("locationsText") or ""):
                continue
            info = self.client.get_json(self._api(posting["externalPath"])).get(
                "jobPostingInfo", {}
            )
            locations = tuple(
                loc
                for loc in [info.get("location"), *(info.get("additionalLocations") or [])]
                if loc
            )
            # `country` describes the primary location only; additional locations are checked
            # by name. Either one in Germany is enough.
            country = (info.get("country") or {}).get("descriptor") or ""
            if not is_in_germany([*locations, country]):
                continue
            yield JobPosting(
                external_id=str(info.get("jobReqId") or info.get("id") or posting["externalPath"]),
                title=(info.get("title") or title).strip(),
                url=info.get("externalUrl")
                or f"{self._cfg.base_url}/{self._cfg.site}{posting['externalPath']}",
                locations=locations,
                description_html=info.get("jobDescription") or "",
                posted_at=_parse_date(info.get("startDate")),
                employment_type_raw=info.get("timeType"),
            )
