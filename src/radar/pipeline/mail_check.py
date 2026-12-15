"""Daily mail run: read new application mails, classify them locally, update the applications.

Steps per run:

1. Search Gmail (read-only) for application words since the last successful run (minus one day,
   so a mail that arrived during the last run is not missed; on the first run: the last
   `MAIL_FIRST_RUN_DAYS` days).
2. Leave out mails an earlier run already handled (stored in `mail_messages` by Gmail id).
3. Oldest first: the rule-based pre-filter, then the local model for the rest.
4. Assign an application mail to one of your applications; apply the status rules.

Every mail is committed on its own, so an interrupted run (model PC switched off) keeps its work.
When it is unclear which application a mail belongs to, nothing is changed: the mail is stored
as unassigned and shows up in the summary. An acknowledgement (or a later step) from a company
you have no application at yet creates one, marked as created automatically.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Protocol

from radar.applications import assign, may_create
from radar.db import applications as app_db
from radar.db.repository import Conn, finish_run, last_successful_run_started_at, start_run
from radar.llm import LLMProvider, LLMStopError
from radar.mail.classify import classify
from radar.mail.gmail import search_query
from radar.mail.message import MailMessage
from radar.mail.prefilter import MailRules, skip_reason

log = logging.getLogger(__name__)


class MailSource(Protocol):
    """The two read-only Gmail calls the run needs (GmailReader, or a fake in tests)."""

    def search(self, query: str, limit: int = 500) -> list[str]: ...

    def message(self, gmail_id: str) -> MailMessage: ...


@dataclass
class CheckSummary:
    since: datetime
    found: int = 0
    already_known: int = 0
    skipped: int = 0
    classified: int = 0
    failed: int = 0
    application_mails: int = 0
    unassigned: int = 0
    created: int = 0
    durations_ms: list[int] = field(default_factory=list)
    changes: list[app_db.Change] = field(default_factory=list)
    stopped: str | None = None

    @property
    def average_seconds(self) -> float:
        d = self.durations_ms
        return sum(d) / len(d) / 1000 if d else 0.0


def run_mail_check(
    conn: Conn,
    source: MailSource,
    provider: LLMProvider,
    rules: MailRules,
    *,
    now: datetime,
    first_run_days: int,
    max_chars: int,
    limit: int = 500,
    on_mail: Callable[[int, int], None] | None = None,
) -> CheckSummary:
    last = last_successful_run_started_at(conn, "mail")
    since = last - timedelta(days=1) if last else now - timedelta(days=first_run_days)
    summary = CheckSummary(since=since)
    run_id = start_run(conn, "mail", now)
    today = now.astimezone().date()
    status = "ok"
    try:
        ids = source.search(search_query(rules.search_terms, since), limit)
        summary.found = len(ids)
        known = app_db.processed_mail_ids(conn, ids) if ids else set()
        summary.already_known = len(known)
        todo = [i for i in reversed(ids) if i not in known]  # Gmail lists newest first
        for number, gmail_id in enumerate(todo, start=1):
            if on_mail:
                on_mail(number, len(todo))
            _handle(conn, source.message(gmail_id), provider, rules, max_chars, today, summary)
    except LLMStopError as exc:
        summary.stopped = str(exc)
        status = "failed"
    finally:
        if status == "ok" and summary.failed:
            status = "partial"
        finish_run(conn, run_id, status)
    return summary


def _handle(
    conn: Conn,
    message: MailMessage,
    provider: LLMProvider,
    rules: MailRules,
    max_chars: int,
    today: date,
    summary: CheckSummary,
) -> None:
    reason = skip_reason(message, rules)
    if reason:
        app_db.save_mail(conn, message, outcome="skipped", skip_reason=reason)
        summary.skipped += 1
        return

    result = classify(provider, message, max_chars=max_chars)
    c = result.classification
    if c is None:
        app_db.save_mail(
            conn,
            message,
            outcome="failed",
            model=provider.model_id,
            duration_ms=result.duration_ms,
            error=result.error,
        )
        summary.failed += 1
        return
    summary.classified += 1
    summary.durations_ms.append(result.duration_ms)

    app_id: int | None = None
    create = False
    if c.ist_bewerbungsmail:
        summary.application_mails += 1
        refs = app_db.application_refs(conn)
        app = assign(refs, company=c.firma, sender=message.sender, job_title=c.stelle)
        if app is not None:
            app_id = app.id
        elif may_create(refs, company=c.firma, sender=message.sender, status=c.status):
            create = True
        else:
            summary.unassigned += 1
    with conn.transaction():
        if create:
            app_id = app_db.create_from_mail(conn, c, message)
        app_db.save_mail(
            conn,
            message,
            outcome="classified",
            classification=c,
            model=provider.model_id,
            duration_ms=result.duration_ms,
            application_id=app_id,
        )
        if app_id is None:
            return
        if create:
            summary.created += 1
            app_db.add_event(
                conn,
                app_id,
                occurred_on=message.received_at.astimezone().date(),
                status="beworben",
                note=app_db.AUTO_NOTE,
                source="mail",
                gmail_id=message.gmail_id,
            )
        change = app_db.apply_mail(conn, app_id, c, message, today)
        if change and create:
            change = replace(change, created=True)
        if change:
            summary.changes.append(change)
