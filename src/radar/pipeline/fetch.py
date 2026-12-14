"""The `fetch` stage: collect postings from every active company and store them with history.

Design rules:

* **One company = one unit of work.** Its postings are first collected completely, then stored in
  one transaction. If anything fails while collecting, nothing is stored for that company and,
  most importantly, none of its postings is marked as closed.
* **One failing source never stops the run.** The error is recorded in `run_sources` and the next
  company is processed.
* **At most one run per day** (fairness towards the career sites), unless forced.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import psycopg

from radar.config import CompanyConfig
from radar.db import repository as repo
from radar.http import PoliteClient, RobotsDisallowedError, SourceBlockedError
from radar.sources import adapter_for

log = logging.getLogger(__name__)

MIN_INTERVAL = timedelta(hours=20)


class TooSoonError(RuntimeError):
    """A successful fetch ran less than MIN_INTERVAL ago."""


@dataclass
class CompanyOutcome:
    slug: str
    status: str
    result: repo.PersistResult = field(default_factory=repo.PersistResult)
    error: str | None = None


@dataclass
class FetchSummary:
    run_id: int
    status: str
    outcomes: list[CompanyOutcome]


def _run_status(outcomes: list[CompanyOutcome]) -> str:
    attempted = [o for o in outcomes if o.status != "skipped_inactive"]
    if not attempted or all(o.status == "ok" for o in attempted):
        return "ok"
    if any(o.status == "ok" for o in attempted):
        return "partial"
    return "failed"


def run_fetch(
    database_url: str,
    companies: list[CompanyConfig],
    client: PoliteClient,
    *,
    only: str | None = None,
    force: bool = False,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> FetchSummary:
    if only and only not in {c.slug for c in companies}:
        raise ValueError(f"unknown company {only!r}")

    with psycopg.connect(database_url, autocommit=True) as conn:
        last = repo.last_successful_run_started_at(conn, "fetch")
        if last and not force and now() - last < MIN_INTERVAL:
            raise TooSoonError(
                f"last successful fetch started at {last.astimezone(UTC):%Y-%m-%d %H:%M} UTC; "
                "at most one run per day (use --force for a manual exception)"
            )
        with conn.transaction():
            company_ids = repo.sync_companies(conn, companies)
        run_id = repo.start_run(conn, "fetch", now())
        outcomes: list[CompanyOutcome] = []

        for company in companies:
            if only and company.slug != only:
                continue
            company_id = company_ids[company.slug]
            if not company.active:
                outcome = CompanyOutcome(
                    company.slug, "skipped_inactive", error=company.excluded_reason
                )
                repo.record_source(conn, run_id, company_id, outcome.status, error=outcome.error)
                outcomes.append(outcome)
                continue

            started_at = now()
            try:
                postings = adapter_for(company, client).fetch_all()
                seen_at = now()
                with conn.transaction():
                    result = repo.persist_company_postings(conn, company_id, postings, seen_at)
                outcome = CompanyOutcome(company.slug, "ok", result)
            except RobotsDisallowedError as exc:
                outcome = CompanyOutcome(company.slug, "skipped_robots", error=str(exc))
            except SourceBlockedError as exc:
                outcome = CompanyOutcome(company.slug, "blocked", error=str(exc))
            except Exception as exc:  # any source error must not stop the whole run
                log.exception("%s: fetch failed", company.slug)
                outcome = CompanyOutcome(
                    company.slug, "failed", error=f"{type(exc).__name__}: {exc}"
                )

            if outcome.status != "ok":
                log.warning("%s: %s - %s", company.slug, outcome.status, outcome.error)
            repo.record_source(
                conn, run_id, company_id, outcome.status, outcome.result, outcome.error, started_at
            )
            outcomes.append(outcome)

        status = _run_status(outcomes)
        repo.finish_run(conn, run_id, status)
    return FetchSummary(run_id=run_id, status=status, outcomes=outcomes)
