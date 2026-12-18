"""Queries ("Rückfragen") against PostgreSQL: migration, mail run, closing in the dashboard.

Synthetic mails and a fake model, as in test_mail_check_db.py.
"""

import shutil
from datetime import date
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from radar.dashboard import writes
from radar.dashboard.app import create_app
from radar.db import applications as app_db
from radar.db.migrate import migrate
from radar.mail.classify import MailClassification
from tests.test_mail_check_db import FakeModel, FakeSource, answer, mail, run

pytestmark = pytest.mark.db

TODAY = date(2027, 1, 10)
# Gmail ids are hex strings; only those get a link to Gmail.
ASK = "18c2a1b3d4e5f601"
ASK2 = "18c2a1b3d4e5f602"
INVITE = "18c2a1b3d4e5f603"


def ask(firma: str, frage: str) -> dict[str, Any]:
    return answer(firma, "rueckfrage") | {"frage": frage}


def one(conn: psycopg.Connection[Any], sql: str, *params: Any) -> Any:
    row = conn.execute(sql, params).fetchone()
    return row if row is None or len(row) > 1 else row[0]


@pytest.fixture
def confirmed(db_url: str) -> str:
    """One application at "Beispiel AG", acknowledged."""
    with psycopg.connect(db_url, autocommit=True) as conn:
        app_id = one(
            conn,
            "INSERT INTO applications (company_name, status) "
            "VALUES ('Beispiel AG', 'eingangsbestaetigung') RETURNING id",
        )
        for status in ("beworben", "eingangsbestaetigung"):
            conn.execute(
                "INSERT INTO application_events (application_id, occurred_on, status, source) "
                "VALUES (%s, '2027-01-01', %s, 'manual')",
                (app_id, status),
            )
    return db_url


def status_of(conn: psycopg.Connection[Any]) -> str:
    return str(one(conn, "SELECT status FROM applications WHERE company_name = 'Beispiel AG'"))


def test_query_mail_opens_a_question_with_its_summary(confirmed: str) -> None:
    with psycopg.connect(confirmed, autocommit=True) as conn:
        source = FakeSource([mail(ASK, 2, "karriere@beispiel.de")])
        run(conn, source, FakeModel([ask("Beispiel AG", "Bitte Zeugnisse nachreichen")]))

        assert status_of(conn) == "rueckfrage"
        assert one(conn, "SELECT question_summary FROM mail_messages") == (
            "Bitte Zeugnisse nachreichen"
        )
        assert one(
            conn, "SELECT gmail_id, previous_status, closed_at FROM application_questions"
        ) == (ASK, "eingangsbestaetigung", None)


def test_closing_goes_back_to_the_status_before_and_is_never_reopened(confirmed: str) -> None:
    with psycopg.connect(confirmed, autocommit=True) as conn:
        source = FakeSource([mail(ASK, 2, "karriere@beispiel.de")])
        run(conn, source, FakeModel([ask("Beispiel AG", "Terminvorschlag bestätigen")]))
        app_id = one(conn, "SELECT id FROM applications")

        assert writes.close_question(conn, app_id, "beantwortet", TODAY) == "eingangsbestaetigung"
        assert status_of(conn) == "eingangsbestaetigung"
        assert one(conn, "SELECT closed_reason FROM application_questions") == "beantwortet"
        assert one(conn, "SELECT note FROM application_events ORDER BY id DESC LIMIT 1") == (
            "Rückfrage beantwortet"
        )
        # Twice (e.g. the form sent again): nothing left to close.
        assert writes.close_question(conn, app_id, "irrelevant", TODAY) is None

        # The same mail applied again (e.g. a retried run) does not reopen the closed question ...
        again = MailClassification.model_validate(ask("Beispiel AG", "Terminvorschlag bestätigen"))
        assert app_db.apply_mail(conn, app_id, again, source.mails[ASK], TODAY) is None
        assert status_of(conn) == "eingangsbestaetigung"
        # ... but a new query mail does.
        source.mails[ASK2] = mail(ASK2, 5, "karriere@beispiel.de")
        run(conn, source, FakeModel([ask("Beispiel AG", "Bitte Gehaltsvorstellung nennen")]))
        assert status_of(conn) == "rueckfrage"
        assert one(conn, "SELECT count(*) FROM application_questions") == 2


def test_a_later_status_closes_the_question_by_itself(confirmed: str) -> None:
    with psycopg.connect(confirmed, autocommit=True) as conn:
        source = FakeSource([mail(ASK, 2, "karriere@beispiel.de")])
        run(conn, source, FakeModel([ask("Beispiel AG", "Bitte Zeugnisse nachreichen")]))
        source.mails[INVITE] = mail(INVITE, 4, "karriere@beispiel.de")
        run(conn, source, FakeModel([answer("Beispiel AG", "interview_einladung")]))

        assert status_of(conn) == "interview_einladung"
        assert one(conn, "SELECT closed_reason FROM application_questions") == "ueberholt"


def test_migration_opens_questions_for_existing_queries(
    empty_database_url: str, migrations_dir: Path, tmp_path: Path
) -> None:
    before = tmp_path / "migrations"
    before.mkdir()
    for f in sorted(migrations_dir.glob("*.sql")):
        if f.name < "0007":
            shutil.copy(f, before / f.name)
    migrate(empty_database_url, before)
    with psycopg.connect(empty_database_url, autocommit=True) as conn:
        app_id = one(
            conn,
            "INSERT INTO applications (company_name, status) "
            "VALUES ('Beispiel AG', 'rueckfrage') RETURNING id",
        )
        conn.execute(
            "INSERT INTO mail_messages (gmail_id, received_at, outcome, status, application_id) "
            "VALUES (%s, '2027-01-02', 'classified', 'rueckfrage', %s)",
            (ASK, app_id),
        )
        for day, status in ((1, "beworben"), (2, "eingangsbestaetigung"), (3, "rueckfrage")):
            conn.execute(
                "INSERT INTO application_events (application_id, occurred_on, status, source) "
                "VALUES (%s, %s, %s, 'mail')",
                (app_id, date(2027, 1, day), status),
            )

    migrate(empty_database_url, migrations_dir)

    with psycopg.connect(empty_database_url) as conn:
        assert one(
            conn,
            "SELECT q.gmail_id, q.previous_status, m.question_summary FROM application_questions q "
            "JOIN mail_messages m USING (gmail_id)",
        ) == (ASK, "eingangsbestaetigung", None)


def _token(page: str) -> str:
    return page.split('name="csrf" value="')[1].split('"')[0]


def test_dashboard_shows_and_closes_questions(confirmed: str) -> None:
    with psycopg.connect(confirmed, autocommit=True) as conn:
        source = FakeSource([mail(ASK, 2, "karriere@beispiel.de")])
        run(conn, source, FakeModel([ask("Beispiel AG", "Bitte Zeugnisse nachreichen")]))
        app_id = one(conn, "SELECT id FROM applications")
        manual = one(
            conn,
            "INSERT INTO applications (company_name, status) "
            "VALUES ('Muster GmbH', 'rueckfrage') RETURNING id",
        )
    client = TestClient(create_app(confirmed))

    page = client.get("/").text
    assert "Offene Rückfragen (2)" in page
    assert "Bitte Zeugnisse nachreichen" in page
    assert f"https://mail.google.com/mail/u/0/#all/{ASK}" in page
    assert "Frage nicht gespeichert, bitte in Gmail ansehen." in page  # no mail, no summary
    detail = client.get(f"/bewerbung/{app_id}").text
    assert "Bitte Zeugnisse nachreichen" in detail and "Beantwortet" in detail
    token = _token(detail)

    url = f"/bewerbung/{app_id}/rueckfrage"
    assert client.post(url, data={"grund": "beantwortet"}).status_code == 403  # no token
    assert client.post(url, data={"csrf": token, "grund": "vielleicht"}).status_code == 422
    done = client.post(
        url,
        data={"csrf": token, "grund": "beantwortet", "zurueck": "liste"},
        follow_redirects=False,
    )
    assert (done.status_code, done.headers["location"]) == (303, "/")
    assert client.post(url, data={"csrf": token, "grund": "beantwortet"}).status_code == 409
    detail = client.get(f"/bewerbung/{app_id}").text
    assert "Rückfrage beantwortet" in detail and "Offene Rückfragen" not in detail

    # Status set before queries were tracked: back to the last other status (or "beworben").
    dismissed = client.post(
        f"/bewerbung/{manual}/rueckfrage",
        data={"csrf": token, "grund": "irrelevant"},
        follow_redirects=False,
    )
    assert dismissed.headers["location"] == f"/bewerbung/{manual}"
    page = client.get("/").text
    assert "Offene Rückfragen" not in page
    assert "Rückfrage als nicht relevant geschlossen" in client.get(f"/bewerbung/{manual}").text
