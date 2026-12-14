"""Importing the old artifact export into PostgreSQL (synthetic data, not real applications)."""

import json
from pathlib import Path

import psycopg
import pytest

from radar.db import applications as app_db

pytestmark = pytest.mark.db

ITEMS = [
    {
        "id": "a1",
        "firma": "Beispiel AG",
        "stelle": "Praktikum Data",
        "datum": "2026-12-01",
        "frist": "",
        "status": "Interview",
        "ort": "Köln",
        "kanal": "Portal",
        "kontakt": "Erika.Mustermann@beispiel.de",
        "link": "",
        "notiz": "meine Notiz",
        "termin": "2027-01-20T14:00",
        "terminArt": "Video-Interview",
        "verlauf": [
            {"d": "2026-12-01", "s": "Beworben", "n": "", "q": "manuell"},
            {"d": "2026-12-05", "s": "Interview", "n": "Einladung", "q": "mail"},
        ],
        "aktualisiert": "2026-12-05T10:00:00Z",
        "mailIds": ["m1", "m2"],
    },
    {
        "id": "a2",
        "firma": "Muster GmbH",
        "stelle": "",
        "datum": "",
        "frist": "2027-01-15",
        "status": "Geplant",
        "verlauf": [],
        "mailIds": [],
    },
]


def test_import_is_idempotent_and_keeps_no_personal_contact(db_url: str, tmp_path: Path) -> None:
    path = tmp_path / "bewerbungen.json"
    path.write_text(json.dumps(ITEMS), encoding="utf-8")
    with psycopg.connect(db_url, autocommit=True) as conn:
        first = app_db.import_artifact(conn, path)
        second = app_db.import_artifact(conn, path)
        rows = conn.execute(
            "SELECT company_name, status, sender_domain, note, appointment_date, "
            "appointment_time, deadline FROM applications ORDER BY import_ref"
        ).fetchall()
        skipped = conn.execute("SELECT count(*) FROM mail_messages").fetchone()
        overview = app_db.overview(conn)
    assert (first.created, first.events, first.mails_marked) == (2, 2, 2)
    assert (second.created, second.unchanged) == (0, 2)
    assert rows[0][:4] == ("Beispiel AG", "interview_einladung", "beispiel.de", "meine Notiz")
    assert str(rows[0][4]) == "2027-01-20" and str(rows[0][5]) == "14:00:00"
    assert rows[1][1] == "gefunden" and str(rows[1][6]) == "2027-01-15"
    assert skipped is not None and skipped[0] == 2
    beispiel = next(r for r in overview if r.company_name == "Beispiel AG")
    assert beispiel.appointment == "2027-01-20 14:00 (Video-Interview)"
    assert str(beispiel.last_change) == "2026-12-05"
