"""The daily mail run against PostgreSQL, with a fake mailbox and a fake model (synthetic mails)."""

from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest

from radar.db import applications as app_db
from radar.llm import LLMError, LLMProvider
from radar.mail.message import MailMessage
from radar.mail.prefilter import MailRules
from radar.pipeline.mail_check import run_mail_check

pytestmark = pytest.mark.db

NOW = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
RULES = MailRules(search_terms=("Bewerbung",), skip_sender_parts=("newsletter",))


def mail(gmail_id: str, day: int, sender: str, subject: str = "Ihre Bewerbung") -> MailMessage:
    return MailMessage(
        gmail_id, "t", datetime(2027, 1, day, 9, 0, tzinfo=UTC), sender, subject, "Text"
    )


def answer(firma: str, status: str, termin: str = "", is_app: bool = True) -> dict[str, Any]:
    return {
        "ist_bewerbungsmail": is_app,
        "firma": firma,
        "stelle": "",
        "status": status,
        "termin": termin,
        "begruendung": "Test.",
    }


class FakeSource:
    def __init__(self, mails: list[MailMessage]) -> None:
        self.mails = {m.gmail_id: m for m in mails}

    def search(self, query: str, limit: int = 500) -> list[str]:
        ordered = sorted(self.mails.values(), key=lambda m: m.received_at, reverse=True)
        return [m.gmail_id for m in ordered][:limit]  # newest first, like Gmail

    def message(self, gmail_id: str) -> MailMessage:
        return self.mails[gmail_id]


class FakeModel(LLMProvider):
    def __init__(self, answers: list[Any]) -> None:
        super().__init__(timeout_seconds=1, min_interval_seconds=0)
        self.model_id = "fake"
        self.answers = answers

    def extract_json(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        item = self.answers.pop(0)
        if isinstance(item, Exception):
            raise item
        return dict(item)

    def _complete(self, system: str, user: str, schema: dict[str, Any]) -> str:
        raise NotImplementedError


def run(conn: psycopg.Connection[Any], source: FakeSource, model: FakeModel) -> Any:
    return run_mail_check(conn, source, model, RULES, now=NOW, first_run_days=90, max_chars=1000)


def test_daily_run_applies_the_status_rules(db_url: str) -> None:
    with psycopg.connect(db_url, autocommit=True) as conn:
        for company in ("Beispiel AG", "Muster GmbH"):
            conn.execute(
                "INSERT INTO applications (company_name, status) VALUES (%s, 'beworben')",
                (company,),
            )
        source = FakeSource(
            [
                mail("m1", 2, "karriere@beispiel.de"),  # receipt confirmation
                mail("m2", 3, "newsletter@beispiel.de", "Neuigkeiten"),  # pre-filter
                mail("m3", 4, "karriere@beispiel.de"),  # interview invitation with a date
                mail("m4", 5, "jobs@neu-firma.de"),  # acknowledgement, no application: created
                mail("m5", 6, "karriere@beispiel.de"),  # late confirmation: never backwards
                mail("m6", 7, "kranich@myworkday.com"),  # model fails twice
                mail("m7", 8, "jobs@fremd.de"),  # rejection, no application: unassigned
                mail("m8", 9, "talent@neu-firma.de"),  # goes to the application m4 created
            ]
        )
        model = FakeModel(
            [
                answer("Beispiel AG", "eingangsbestaetigung"),
                answer("Beispiel AG", "interview_einladung", "2027-01-20T14:00"),
                answer("Neu Firma GmbH", "eingangsbestaetigung"),
                answer("Beispiel AG", "eingangsbestaetigung"),
                LLMError("broken"),
                LLMError("broken"),
                answer("Fremd AG", "absage"),
                answer("Neu Firma", "interview_einladung", "2027-01-25"),
            ]
        )
        first = run(conn, source, model)
        beispiel = conn.execute(
            "SELECT status, appointment_date, appointment_time, appointment_kind "
            "FROM applications WHERE company_name = 'Beispiel AG'"
        ).fetchone()
        stored = conn.execute(
            "SELECT gmail_id, outcome, application_id IS NOT NULL, sender_domain "
            "FROM mail_messages ORDER BY gmail_id"
        ).fetchall()
        run_status = conn.execute("SELECT status FROM runs WHERE command = 'mail'").fetchone()
        rows = {r.company_name: r for r in app_db.overview(conn)}
        created = conn.execute(
            "SELECT status, applied_on, sender_domain, created_by FROM applications "
            "WHERE company_name = 'Neu Firma GmbH'"
        ).fetchone()
        created_events = conn.execute(
            "SELECT e.status, e.source FROM application_events e JOIN applications a "
            "ON a.id = e.application_id WHERE a.company_name = 'Neu Firma GmbH' ORDER BY e.id"
        ).fetchall()

        # Second run: only the failed mail is looked at again.
        model.answers = [answer("Kranich", "sonstiges")]
        second = run(conn, source, model)

    assert (first.found, first.skipped, first.classified, first.failed) == (8, 1, 6, 1)
    assert (first.application_mails, first.unassigned, first.created) == (6, 1, 1)
    assert [(c.company_name, c.old, c.new, c.created) for c in first.changes] == [
        ("Beispiel AG", "beworben", "eingangsbestaetigung", False),
        ("Beispiel AG", "eingangsbestaetigung", "interview_einladung", False),
        ("Neu Firma GmbH", "beworben", "eingangsbestaetigung", True),
        ("Neu Firma GmbH", "eingangsbestaetigung", "interview_einladung", False),
    ]
    assert created is not None
    assert (created[0], str(created[1]), created[2], created[3]) == (
        "interview_einladung", "2027-01-05", "neu-firma.de", "mail"
    )  # fmt: skip
    assert created_events == [
        ("beworben", "mail"), ("eingangsbestaetigung", "mail"), ("interview_einladung", "mail")
    ]  # fmt: skip
    assert "Fremd AG" not in rows
    assert beispiel is not None
    assert (beispiel[0], str(beispiel[1]), str(beispiel[2]), beispiel[3]) == (
        "interview_einladung",
        "2027-01-20",
        "14:00:00",
        "Interview",
    )
    assert [s[1] for s in stored] == [
        "classified", "skipped", "classified", "classified", "classified", "failed",
        "classified", "classified",
    ]  # fmt: skip
    assert all("@" not in s[3] for s in stored)  # only the domain is kept
    assert run_status == ("partial",)
    assert rows["Beispiel AG"].changed_recently and not rows["Muster GmbH"].changed_recently
    assert (second.found, second.already_known, second.classified, second.failed) == (8, 7, 1, 0)
    assert model.answers == []
