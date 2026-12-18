"""Database access for the application tracker (hand-written SQL, like the rest of the radar)."""

import json
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal

from radar.applications import (
    ARTIFACT_STATUS,
    Appointment,
    AppRef,
    Status,
    is_ats,
    keep_appointment,
    mail_status,
    next_status,
    parse_appointment,
)
from radar.db import questions
from radar.db.repository import Conn
from radar.mail.classify import MailClassification
from radar.mail.message import MailMessage

log = logging.getLogger(__name__)


def application_refs(conn: Conn) -> list[AppRef]:
    rows = conn.execute(
        "SELECT id, company_name, title, sender_domain, status FROM applications ORDER BY id"
    ).fetchall()
    return [AppRef(*row) for row in rows]


def processed_mail_ids(conn: Conn, ids: list[str]) -> set[str]:
    """Mails a run must not look at again. Failed ones are retried in the next run."""
    rows = conn.execute(
        "SELECT gmail_id FROM mail_messages WHERE gmail_id = ANY(%s) AND outcome <> 'failed'",
        (ids,),
    ).fetchall()
    return {r[0] for r in rows}


def save_mail(
    conn: Conn,
    message: MailMessage,
    *,
    outcome: Literal["skipped", "classified", "failed"],
    skip_reason: str | None = None,
    classification: MailClassification | None = None,
    model: str | None = None,
    duration_ms: int | None = None,
    error: str | None = None,
    application_id: int | None = None,
) -> None:
    """Store what the tracker found out about a mail. The body is never stored, and of the
    sender only the domain (no personal address of a recruiter)."""
    c = classification
    conn.execute(
        """
        INSERT INTO mail_messages (gmail_id, thread_id, received_at, sender_domain, subject,
            outcome, skip_reason, is_application_mail, status, company, job_title, appointment,
            reason, question_summary, model, duration_ms, error, application_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (gmail_id) DO UPDATE SET
            outcome = EXCLUDED.outcome, skip_reason = EXCLUDED.skip_reason,
            is_application_mail = EXCLUDED.is_application_mail, status = EXCLUDED.status,
            company = EXCLUDED.company, job_title = EXCLUDED.job_title,
            appointment = EXCLUDED.appointment, reason = EXCLUDED.reason,
            question_summary = EXCLUDED.question_summary,
            model = EXCLUDED.model, duration_ms = EXCLUDED.duration_ms, error = EXCLUDED.error,
            application_id = EXCLUDED.application_id, processed_at = now()
        """,
        (
            message.gmail_id,
            message.thread_id,
            message.received_at,
            message.sender_domain,
            message.subject,
            outcome,
            skip_reason,
            c.ist_bewerbungsmail if c else None,
            c.status if c else None,
            c.firma if c else None,
            c.stelle if c else None,
            c.termin if c else None,
            c.begruendung if c else None,
            (c.frage or None) if c else None,
            model,
            duration_ms,
            error,
            application_id,
        ),
    )


@dataclass(frozen=True)
class Change:
    """What one mail changed in one application."""

    application_id: int
    company_name: str
    title: str
    old: Status
    new: Status
    appointment: Appointment | None = None  # set when the mail brought a new appointment
    created: bool = False  # the mail created this application


def apply_mail(
    conn: Conn, application_id: int, c: MailClassification, message: MailMessage, today: date
) -> Change | None:
    """Apply the status rules of `radar.applications` to one assigned mail.

    The status only moves forward (or to a final status); the same status again only adds a
    history entry. A new appointment is kept when it is ahead and not earlier than a current one.
    Returns the change, or None when the application stays as it was.
    """
    row = conn.execute(
        "SELECT company_name, title, status, appointment_date, appointment_time "
        "FROM applications WHERE id = %s FOR UPDATE",
        (application_id,),
    ).fetchone()
    if row is None:
        return None
    company, title, current, appt_day, appt_time = row
    if c.status == "rueckfrage" and questions.opened_by(conn, message.gmail_id):
        return None  # this mail's query was already handled: never reopen it
    new = mail_status(c.status)
    target = next_status(current, new) if new else None
    before = Appointment(appt_day, appt_time) if appt_day else None
    proposed = parse_appointment(c.termin)
    after = keep_appointment(before, proposed, today) if proposed else before
    appointment_changed = after != before

    if target or appointment_changed:
        kind = "Interview" if c.status == "interview_einladung" else "Termin"
        conn.execute(
            """
            UPDATE applications SET status = %s, appointment_date = %s, appointment_time = %s,
                appointment_kind = CASE WHEN %s THEN %s ELSE appointment_kind END,
                updated_at = now()
            WHERE id = %s
            """,
            (
                target or current,
                after.day if after else None,
                after.at if after else None,
                appointment_changed,
                kind,
                application_id,
            ),
        )
    if target is not None:
        questions.status_changed(conn, application_id, current, target, message.gmail_id)
    elif new == "rueckfrage" and current == "rueckfrage":
        questions.follow_up(conn, application_id, message.gmail_id)
    if new is not None and (target is not None or new == current):
        conn.execute(
            "INSERT INTO application_events (application_id, occurred_on, status, note, source, "
            "gmail_id) VALUES (%s, %s, %s, %s, 'mail', %s)",
            (
                application_id,
                message.received_at.astimezone().date(),
                target or current,
                c.begruendung[:300],
                message.gmail_id,
            ),
        )
    if not target and not appointment_changed:
        return None
    return Change(
        application_id,
        company,
        title,
        current,
        target or current,
        after if appointment_changed else None,
    )


AUTO_NOTE = "Automatisch angelegt aus einer Mail"


def create_from_mail(conn: Conn, c: MailClassification, message: MailMessage) -> int:
    """Create an application for a mail that proves one was sent (see `may_create`).

    It starts as "beworben" on the day the mail arrived; `apply_mail` then moves it to the
    mail's status. Only the sender domain is kept, and not for applicant tracking systems.
    """
    domain = "" if is_ats(message.sender_domain) else message.sender_domain
    row = conn.execute(
        """
        INSERT INTO applications (company_name, title, status, applied_on, sender_domain,
            created_by)
        VALUES (%s, %s, 'beworben', %s, %s, 'mail') RETURNING id
        """,
        (
            c.firma.strip()[:200],
            c.stelle.strip()[:300],
            message.received_at.astimezone().date(),
            domain,
        ),
    ).fetchone()
    assert row is not None  # noqa: S101 - RETURNING always yields a row
    return int(row[0])


def add_event(
    conn: Conn,
    application_id: int,
    *,
    occurred_on: date,
    status: Status,
    note: str,
    source: Literal["mail", "manual", "import"],
    gmail_id: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO application_events (application_id, occurred_on, status, note, source, "
        "gmail_id) VALUES (%s, %s, %s, %s, %s, %s)",
        (application_id, occurred_on, status, note[:300], source, gmail_id),
    )


def _domain_of(address: str) -> str:
    """Keep only the domain of a contact address: no personal data of recruiters."""
    return address.rpartition("@")[2].strip().lower() if "@" in address else ""


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


@dataclass
class ImportSummary:
    created: int = 0
    unchanged: int = 0
    events: int = 0
    mails_marked: int = 0


def import_artifact(conn: Conn, path: Path) -> ImportSummary:
    """Import the export of the earlier tracker (`bewerbungen.json`). Running it again
    changes nothing: every entry carries its artifact id as `import_ref`."""
    items: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    summary = ImportSummary()
    for item in items:
        status: Status = ARTIFACT_STATUS[item["status"]]
        appointment = parse_appointment(item.get("termin") or "")
        row = conn.execute(
            """
            INSERT INTO applications (company_name, title, status, applied_on, deadline,
                location, channel, sender_domain, link, note, appointment_date,
                appointment_time, appointment_kind, import_ref, created_by, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'import',
                    coalesce(%s, now()))
            ON CONFLICT (import_ref) DO NOTHING
            RETURNING id
            """,
            (
                item["firma"],
                item.get("stelle") or "",
                status,
                _date(item.get("datum")),
                _date(item.get("frist")),
                item.get("ort") or "",
                item.get("kanal") or "",
                _domain_of(item.get("kontakt") or ""),
                item.get("link") or "",
                item.get("notiz") or "",
                appointment.day if appointment else None,
                appointment.at if appointment else None,
                item.get("terminArt") or "" if appointment else "",
                item["id"],
                item.get("aktualisiert"),
            ),
        ).fetchone()
        if row is None:
            summary.unchanged += 1
            continue
        summary.created += 1
        app_id = row[0]
        for event in item.get("verlauf") or []:
            occurred = _date(event.get("d")) or _date(item.get("datum")) or date.today()
            conn.execute(
                "INSERT INTO application_events (application_id, occurred_on, status, note, "
                "source) VALUES (%s, %s, %s, %s, 'import')",
                (app_id, occurred, ARTIFACT_STATUS[event["s"]], event.get("n") or ""),
            )
            summary.events += 1
        # Mails the artifact already handled must not be processed a second time.
        seen = item.get("aktualisiert") or datetime.now(UTC).isoformat()
        for gmail_id in item.get("mailIds") or []:
            done = conn.execute(
                "INSERT INTO mail_messages (gmail_id, received_at, outcome, skip_reason, "
                "application_id) VALUES (%s, %s, 'skipped', 'handled by the old artifact', %s) "
                "ON CONFLICT (gmail_id) DO NOTHING",
                (gmail_id, seen, app_id),
            )
            summary.mails_marked += done.rowcount
    log.info("artifact import: %s", summary)
    return summary


@dataclass(frozen=True)
class ApplicationRow:
    id: int
    company_name: str
    title: str
    status: Status
    last_change: date | None
    appointment: str
    note: str
    changed_recently: bool  # a mail changed status or appointment in the last 24 hours


def overview(conn: Conn) -> list[ApplicationRow]:
    rows = conn.execute(
        """
        SELECT a.id, a.company_name, a.title, a.status,
               (SELECT max(e.occurred_on) FROM application_events e WHERE e.application_id = a.id),
               coalesce(to_char(a.appointment_date, 'YYYY-MM-DD') ||
                        coalesce(' ' || to_char(a.appointment_time, 'HH24:MI'), '') ||
                        CASE WHEN a.appointment_kind <> '' THEN ' (' || a.appointment_kind || ')'
                             ELSE '' END, ''),
               a.note,
               EXISTS (SELECT 1 FROM application_events e
                       WHERE e.application_id = a.id AND e.source = 'mail'
                         AND e.created_at > now() - interval '24 hours')
        FROM applications a
        ORDER BY a.updated_at DESC, a.id
        """
    ).fetchall()
    return [ApplicationRow(*r) for r in rows]
