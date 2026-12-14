"""Database access for the application tracker (hand-written SQL, like the rest of the radar)."""

import json
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from radar.applications import ARTIFACT_STATUS, AppRef, Status, parse_appointment
from radar.db.repository import Conn

log = logging.getLogger(__name__)


def application_refs(conn: Conn) -> list[AppRef]:
    rows = conn.execute(
        "SELECT id, company_name, title, sender_domain, status FROM applications ORDER BY id"
    ).fetchall()
    return [AppRef(*row) for row in rows]


def processed_mail_ids(conn: Conn, ids: list[str]) -> set[str]:
    rows = conn.execute(
        "SELECT gmail_id FROM mail_messages WHERE gmail_id = ANY(%s)", (ids,)
    ).fetchall()
    return {r[0] for r in rows}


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
                appointment_time, appointment_kind, import_ref, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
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


def overview(conn: Conn) -> list[ApplicationRow]:
    rows = conn.execute(
        """
        SELECT a.id, a.company_name, a.title, a.status,
               (SELECT max(e.occurred_on) FROM application_events e WHERE e.application_id = a.id),
               coalesce(to_char(a.appointment_date, 'YYYY-MM-DD') ||
                        coalesce(' ' || to_char(a.appointment_time, 'HH24:MI'), '') ||
                        CASE WHEN a.appointment_kind <> '' THEN ' (' || a.appointment_kind || ')'
                             ELSE '' END, ''),
               a.note
        FROM applications a
        ORDER BY a.updated_at DESC, a.id
        """
    ).fetchall()
    return [ApplicationRow(*r) for r in rows]
