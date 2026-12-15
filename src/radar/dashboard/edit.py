"""Entering and correcting applications in the dashboard: form parsing and validation.

Pure functions, no database access. The forms are plain HTML forms
(application/x-www-form-urlencoded), parsed with the standard library, so no extra package is
needed for file uploads the dashboard never accepts.
"""

from dataclasses import dataclass
from datetime import date, time
from urllib.parse import parse_qs

from radar.applications import STATUSES, Status

MAX_BODY = 20_000  # bytes; a form with a long note stays far below this
LIMITS = {
    "firma": 200,
    "stelle": 300,
    "ort": 200,
    "ueber": 100,
    "link": 1000,
    "notiz": 4000,
    "termin_art": 100,
}


def parse_form(body: bytes) -> dict[str, str]:
    """Last value per field, surrounding spaces removed."""
    fields = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
    return {key: values[-1].strip() for key, values in fields.items()}


@dataclass(frozen=True)
class ApplicationInput:
    company_name: str
    title: str
    status: Status
    applied_on: date | None
    deadline: date | None
    location: str
    channel: str
    link: str
    note: str
    appointment_date: date | None
    appointment_time: time | None
    appointment_kind: str


def _date(value: str, label: str, errors: list[str]) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        errors.append(f"{label}: kein gültiges Datum.")
        return None


def _time(value: str, errors: list[str]) -> time | None:
    if not value:
        return None
    try:
        return time.fromisoformat(value)
    except ValueError:
        errors.append("Uhrzeit: keine gültige Uhrzeit.")
        return None


def read_status(value: str) -> Status | None:
    return next((s for s in STATUSES if s == value), None)


def validate(form: dict[str, str]) -> tuple[ApplicationInput | None, list[str]]:
    """The checked input, or None and the error messages (German, shown in the form)."""
    errors: list[str] = []
    for field, limit in LIMITS.items():
        if len(form.get(field, "")) > limit:
            errors.append(f"{field}: höchstens {limit} Zeichen.")
    company = form.get("firma", "")
    if not company:
        errors.append("Firma fehlt.")
    status = read_status(form.get("status", ""))
    if status is None:
        errors.append("Unbekannter Status.")
    link = form.get("link", "")
    # Only web links: a "javascript:" link would run code when it is clicked.
    if link and not link.lower().startswith(("https://", "http://")):
        errors.append("Link muss mit https:// oder http:// beginnen.")
    applied = _date(form.get("beworben", ""), "Beworben am", errors)
    deadline = _date(form.get("frist", ""), "Frist", errors)
    appt_day = _date(form.get("termin_datum", ""), "Termin", errors)
    appt_time = _time(form.get("termin_zeit", ""), errors)
    if appt_time and not appt_day:
        errors.append("Uhrzeit ohne Termin-Datum.")
    if errors or status is None:
        return None, errors
    return (
        ApplicationInput(
            company_name=company,
            title=form.get("stelle", ""),
            status=status,
            applied_on=applied,
            deadline=deadline,
            location=form.get("ort", ""),
            channel=form.get("ueber", ""),
            link=link,
            note=form.get("notiz", ""),
            appointment_date=appt_day,
            appointment_time=appt_time,
            appointment_kind=form.get("termin_art", "") if appt_day else "",
        ),
        [],
    )
