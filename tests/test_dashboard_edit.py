"""Form parsing and validation of the dashboard (no database)."""

from datetime import date, time

from radar.dashboard.edit import parse_form, validate


def test_parse_form_keeps_umlauts_and_trims() -> None:
    form = parse_form(b"firma=+M%C3%BChlbach+GmbH+&status=beworben&notiz=")
    assert form == {"firma": "Mühlbach GmbH", "status": "beworben", "notiz": ""}


def test_valid_input() -> None:
    entry, errors = validate(
        {
            "firma": "Beispiel AG",
            "status": "interview_einladung",
            "beworben": "2027-01-04",
            "termin_datum": "2027-01-20",
            "termin_zeit": "14:30",
            "termin_art": "Interview",
            "link": "https://example.com/stelle",
        }
    )
    assert errors == []
    assert entry is not None
    assert (entry.applied_on, entry.appointment_date, entry.appointment_time) == (
        date(2027, 1, 4),
        date(2027, 1, 20),
        time(14, 30),
    )


def test_invalid_input_is_explained() -> None:
    entry, errors = validate(
        {
            "firma": "",
            "status": "erfunden",
            "beworben": "gestern",
            "termin_zeit": "14:30",
            "link": "javascript:alert(1)",
            "notiz": "x" * 5000,
        }
    )
    assert entry is None
    assert len(errors) == 6


def test_appointment_kind_needs_a_date() -> None:
    entry, _ = validate({"firma": "A", "status": "beworben", "termin_art": "Interview"})
    assert entry is not None and entry.appointment_kind == ""
