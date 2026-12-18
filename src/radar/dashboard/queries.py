"""Read-only queries for the dashboard. Hand-written SQL, like the rest of the radar."""

import re
from dataclasses import dataclass
from datetime import date, datetime, time

from radar.applications import Status
from radar.db.repository import Conn

#: Labels and colours taken over from the old artifact dashboard.
STATUS_LABEL: dict[Status, str] = {
    "gefunden": "Geplant",
    "beworben": "Beworben",
    "eingangsbestaetigung": "Bestätigt",
    "in_pruefung": "In Prüfung",
    "rueckfrage": "Rückfrage",
    "interview_einladung": "Interview",
    "zusage": "Zusage",
    "absage": "Absage",
    "zurueckgezogen": "Zurückgezogen",
}
STATUS_COLOR: dict[Status, str] = {
    "gefunden": "#0f766e",
    "beworben": "#3a3a3a",
    "eingangsbestaetigung": "#1e3a8a",
    "in_pruefung": "#854d0e",
    "rueckfrage": "#9a3412",
    "interview_einladung": "#2563eb",
    "zusage": "#15803d",
    "absage": "#991b1b",
    "zurueckgezogen": "#27272a",
}
#: Still waiting for an answer: neither planned nor decided.
OPEN: frozenset[Status] = frozenset(STATUS_LABEL) - {
    "gefunden",
    "zusage",
    "absage",
    "zurueckgezogen",
}


@dataclass(frozen=True)
class Application:
    id: int
    company: str
    title: str
    location: str
    status: Status
    applied_on: date | None
    deadline: date | None
    appointment_date: date | None
    appointment_time: time | None
    appointment_kind: str
    channel: str
    link: str
    note: str
    last_move: date | None
    changed_recently: bool
    mail_count: int
    job_id: int | None
    created_by: str

    @property
    def is_open(self) -> bool:
        return self.status in OPEN

    def next_date(self, today: date) -> date | None:
        """The next appointment, or for a planned application its deadline (if still ahead)."""
        if self.appointment_date and self.appointment_date >= today:
            return self.appointment_date
        if self.status == "gefunden" and self.deadline and self.deadline >= today:
            return self.deadline
        return None


_APPLICATION_COLUMNS = """
    a.id, a.company_name, a.title, a.location, a.status, a.applied_on, a.deadline,
    a.appointment_date, a.appointment_time, a.appointment_kind, a.channel, a.link, a.note,
    coalesce((SELECT max(e.occurred_on) FROM application_events e WHERE e.application_id = a.id),
             a.applied_on),
    EXISTS (SELECT 1 FROM application_events e
            WHERE e.application_id = a.id AND e.source = 'mail'
              AND e.created_at > now() - interval '24 hours'),
    (SELECT count(*) FROM mail_messages m WHERE m.application_id = a.id
       AND m.outcome = 'classified'),
    a.job_id, a.created_by
"""


def applications(conn: Conn) -> list[Application]:
    rows = conn.execute(
        f"SELECT {_APPLICATION_COLUMNS} FROM applications a ORDER BY a.updated_at DESC, a.id"  # noqa: S608 - constant column list
    ).fetchall()
    return [Application(*r) for r in rows]


def application(conn: Conn, application_id: int) -> Application | None:
    row = conn.execute(
        f"SELECT {_APPLICATION_COLUMNS} FROM applications a WHERE a.id = %s",  # noqa: S608 - constant column list
        (application_id,),
    ).fetchone()
    return Application(*row) if row else None


_GMAIL_ID = re.compile(r"^[0-9a-f]{8,32}$")


@dataclass(frozen=True)
class Question:
    """An application in status `rueckfrage`: what was asked (if the model summarised it)."""

    application_id: int
    company: str
    title: str
    summary: str | None
    gmail_id: str | None
    since: date | None

    @property
    def gmail_url(self) -> str | None:
        """Link to the mail in Gmail; only the message id goes into it."""
        if self.gmail_id and _GMAIL_ID.match(self.gmail_id):
            return f"https://mail.google.com/mail/u/0/#all/{self.gmail_id}"
        return None


def open_questions(conn: Conn) -> dict[int, Question]:
    """Every application in status `rueckfrage`, oldest query first."""
    rows = conn.execute(
        """
        SELECT a.id, a.company_name, a.title, m.question_summary, q.gmail_id,
               coalesce(q.opened_at, a.updated_at)::date
        FROM applications a
        LEFT JOIN application_questions q ON q.application_id = a.id AND q.closed_at IS NULL
        LEFT JOIN mail_messages m ON m.gmail_id = q.gmail_id
        WHERE a.status = 'rueckfrage'
        ORDER BY 6, a.id
        """
    ).fetchall()
    return {r[0]: Question(*r) for r in rows}


@dataclass(frozen=True)
class Event:
    occurred_on: date
    status: Status
    note: str
    source: str


def events(conn: Conn, application_id: int) -> list[Event]:
    rows = conn.execute(
        "SELECT occurred_on, status, note, source FROM application_events "
        "WHERE application_id = %s ORDER BY occurred_on DESC, id DESC",
        (application_id,),
    ).fetchall()
    return [Event(*r) for r in rows]


@dataclass(frozen=True)
class Mail:
    received_at: datetime
    subject: str
    sender_domain: str
    status: str | None
    reason: str | None
    company: str | None
    application_id: int | None


def mails_of(conn: Conn, application_id: int) -> list[Mail]:
    rows = conn.execute(
        "SELECT received_at, subject, sender_domain, status, reason, company, application_id "
        "FROM mail_messages WHERE application_id = %s AND outcome = 'classified' "
        "ORDER BY received_at DESC",
        (application_id,),
    ).fetchall()
    return [Mail(*r) for r in rows]


def unassigned_mails(conn: Conn, limit: int = 50) -> list[Mail]:
    """Recognised as application mails, but not assigned: the user decides what they are."""
    rows = conn.execute(
        "SELECT received_at, subject, sender_domain, status, reason, company, application_id "
        "FROM mail_messages WHERE is_application_mail AND application_id IS NULL "
        "ORDER BY received_at DESC LIMIT %s",
        (limit,),
    ).fetchall()
    return [Mail(*r) for r in rows]


@dataclass(frozen=True)
class Run:
    command: str
    started_at: datetime
    status: str


def last_runs(conn: Conn) -> dict[str, Run]:
    rows = conn.execute(
        "SELECT DISTINCT ON (command) command, started_at, status FROM runs "
        "ORDER BY command, started_at DESC"
    ).fetchall()
    return {r[0]: Run(*r) for r in rows}


# ---------------------------------------------------------------------------------------------
# Postings tab (radar matches)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Posting:
    job_id: int
    rating: str
    score: float
    fits_wishes: bool
    company: str
    title: str
    places: str
    first_seen: datetime
    wish_violations: list[str]
    missing_must: list[str]
    url: str
    application_status: Status | None


def match_profile(conn: Conn, preferred: str | None) -> str | None:
    """The profile to show: the configured one, else the one matched most recently."""
    if preferred:
        return preferred
    row = conn.execute(
        "SELECT profile_id FROM profile_matches ORDER BY computed_at DESC LIMIT 1"
    ).fetchone()
    return str(row[0]) if row else None


def postings(conn: Conn, profile_id: str, limit: int = 300) -> list[Posting]:
    rows = conn.execute(
        """
        SELECT j.id, m.rating, m.score, m.fits_wishes, c.name, j.title,
               coalesce((SELECT string_agg(DISTINCT coalesce(l.city, l.raw), ', ')
                         FROM job_locations l WHERE l.job_id = j.id), ''),
               j.first_seen_at, m.wish_violations, m.missing_must, j.url,
               (SELECT a.status FROM applications a WHERE a.job_id = j.id
                ORDER BY a.updated_at DESC LIMIT 1)
        FROM profile_matches m
        JOIN jobs j ON j.id = m.job_id AND j.closed_at IS NULL
        JOIN companies c ON c.id = j.company_id
        WHERE m.profile_id = %s
        ORDER BY m.fits_wishes DESC, m.score DESC, j.first_seen_at DESC
        LIMIT %s
        """,
        (profile_id, limit),
    ).fetchall()
    return [Posting(*r) for r in rows]
