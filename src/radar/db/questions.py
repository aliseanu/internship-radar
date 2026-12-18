"""Queries ("Rückfragen") of an application: opened when the status becomes `rueckfrage`,
closed when the user answers or dismisses them, or when the status moves on by itself.

All functions run inside the caller's transaction.
"""

from typing import Literal

from radar.applications import Status
from radar.db.repository import Conn

CloseReason = Literal["beantwortet", "irrelevant", "ueberholt"]

#: Fallback when no status before the query is known (e.g. an imported application).
DEFAULT_PREVIOUS: Status = "beworben"


def status_changed(
    conn: Conn, application_id: int, old: Status, new: Status, gmail_id: str | None = None
) -> None:
    """Keep the queries in step with a status change of an application."""
    if new == "rueckfrage" and old != "rueckfrage":
        open_question(conn, application_id, previous_status=old, gmail_id=gmail_id)
    elif old == "rueckfrage" and new != "rueckfrage":
        close_open(conn, application_id, "ueberholt")


def open_question(
    conn: Conn, application_id: int, *, previous_status: Status, gmail_id: str | None
) -> bool:
    """Open a query; False if this mail already opened one (also a closed one: never reopen)."""
    if gmail_id is not None and opened_by(conn, gmail_id):
        return False
    previous = DEFAULT_PREVIOUS if previous_status == "rueckfrage" else previous_status
    inserted = conn.execute(
        "INSERT INTO application_questions (application_id, gmail_id, previous_status) "
        "VALUES (%s, %s, %s) ON CONFLICT (application_id) WHERE closed_at IS NULL DO NOTHING",
        (application_id, gmail_id, previous),
    )
    return inserted.rowcount == 1


def opened_by(conn: Conn, gmail_id: str) -> bool:
    """True if this mail already opened a query (open or closed)."""
    row = conn.execute(
        "SELECT 1 FROM application_questions WHERE gmail_id = %s", (gmail_id,)
    ).fetchone()
    return row is not None


def follow_up(conn: Conn, application_id: int, gmail_id: str) -> None:
    """Another query mail while a query is open: show the newest one."""
    if opened_by(conn, gmail_id):
        return
    conn.execute(
        "UPDATE application_questions SET gmail_id = %s "
        "WHERE application_id = %s AND closed_at IS NULL",
        (gmail_id, application_id),
    )


def close_open(conn: Conn, application_id: int, reason: CloseReason) -> Status | None:
    """Close the open query; returns the status before it, or None if none was open."""
    row = conn.execute(
        "UPDATE application_questions SET closed_at = now(), closed_reason = %s "
        "WHERE application_id = %s AND closed_at IS NULL RETURNING previous_status",
        (reason, application_id),
    ).fetchone()
    return row[0] if row else None


def status_before_query(conn: Conn, application_id: int) -> Status:
    """For a query without a record (status set before queries were tracked): the last other
    status in the history."""
    row = conn.execute(
        "SELECT status FROM application_events WHERE application_id = %s "
        "AND status <> 'rueckfrage' ORDER BY occurred_on DESC, id DESC LIMIT 1",
        (application_id,),
    ).fetchone()
    return row[0] if row else DEFAULT_PREVIOUS
