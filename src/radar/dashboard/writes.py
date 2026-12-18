"""The only database writes of the dashboard: enter, correct and (if created by a mail) delete an
application, and close a query ("Rückfrage"). Every page keeps its read-only session; only
these functions get a session that may write, each change in one transaction.

A status set by hand may also go backwards (to correct a mistake); it is recorded as a "manual"
event, so the history shows who changed what.
"""

from datetime import date
from typing import Literal

from radar.applications import Status
from radar.dashboard.edit import ApplicationInput
from radar.db import questions
from radar.db.repository import Conn

_FIELDS = (
    "company_name, title, status, applied_on, deadline, location, channel, link, note, "
    "appointment_date, appointment_time, appointment_kind"
)


def _values(a: ApplicationInput) -> tuple[object, ...]:
    return (
        a.company_name,
        a.title,
        a.status,
        a.applied_on,
        a.deadline,
        a.location,
        a.channel,
        a.link,
        a.note,
        a.appointment_date,
        a.appointment_time,
        a.appointment_kind,
    )


def _event(conn: Conn, application_id: int, on: date, status: Status, note: str) -> None:
    conn.execute(
        "INSERT INTO application_events (application_id, occurred_on, status, note, source) "
        "VALUES (%s, %s, %s, %s, 'manual')",
        (application_id, on, status, note[:300]),
    )


def create(conn: Conn, a: ApplicationInput, today: date) -> int:
    with conn.transaction():
        row = conn.execute(
            f"INSERT INTO applications ({_FIELDS}, created_by) "  # noqa: S608 - constant column list
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'manual') RETURNING id",
            _values(a),
        ).fetchone()
        assert row is not None  # noqa: S101 - RETURNING always yields a row
        app_id = int(row[0])
        on = a.applied_on if a.status == "beworben" and a.applied_on else today
        _event(conn, app_id, on, a.status, "Von dir eingetragen")
    return app_id


def update(conn: Conn, application_id: int, a: ApplicationInput, today: date) -> bool:
    """Save all fields; a changed status adds a history entry. False if the id is unknown."""
    with conn.transaction():
        row = conn.execute(
            "SELECT status FROM applications WHERE id = %s FOR UPDATE", (application_id,)
        ).fetchone()
        if row is None:
            return False
        conn.execute(
            f"UPDATE applications SET ({_FIELDS}, updated_at) = "  # noqa: S608 - constant column list
            "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now()) WHERE id = %s",
            (*_values(a), application_id),
        )
        if row[0] != a.status:
            _event(conn, application_id, today, a.status, "Von dir geändert")
            questions.status_changed(conn, application_id, row[0], a.status)
    return True


def set_status(conn: Conn, application_id: int, new: Status, note: str, today: date) -> bool:
    with conn.transaction():
        row = conn.execute(
            "SELECT status FROM applications WHERE id = %s FOR UPDATE", (application_id,)
        ).fetchone()
        if row is None:
            return False
        conn.execute(
            "UPDATE applications SET status = %s, updated_at = now() WHERE id = %s",
            (new, application_id),
        )
        _event(conn, application_id, today, new, note or "Von dir geändert")
        questions.status_changed(conn, application_id, row[0], new)
    return True


QUESTION_NOTES = {
    "beantwortet": "Rückfrage beantwortet",
    "irrelevant": "Rückfrage als nicht relevant geschlossen",
}


def close_question(
    conn: Conn,
    application_id: int,
    reason: Literal["beantwortet", "irrelevant"],
    today: date,
) -> Status | None:
    """Close the open query and go back to the status before it. None if the application is not
    (or no longer) in status `rueckfrage`, e.g. because the form was sent twice."""
    with conn.transaction():
        row = conn.execute(
            "SELECT status FROM applications WHERE id = %s FOR UPDATE", (application_id,)
        ).fetchone()
        if row is None or row[0] != "rueckfrage":
            return None
        previous = questions.close_open(conn, application_id, reason)
        if previous is None:  # status set before queries were tracked: record the closing too
            previous = questions.status_before_query(conn, application_id)
            questions.open_question(conn, application_id, previous_status=previous, gmail_id=None)
            questions.close_open(conn, application_id, reason)
        conn.execute(
            "UPDATE applications SET status = %s, updated_at = now() WHERE id = %s",
            (previous, application_id),
        )
        _event(conn, application_id, today, previous, QUESTION_NOTES[reason])
    return previous


def delete_created_by_mail(conn: Conn, application_id: int) -> bool:
    """Delete an application the mail run created by mistake. Entries you made or imported
    cannot be deleted here. Its mails stay stored, unassigned, so they are not judged again."""
    with conn.transaction():
        done = conn.execute(
            "DELETE FROM applications WHERE id = %s AND created_by = 'mail'", (application_id,)
        )
    return done.rowcount == 1
