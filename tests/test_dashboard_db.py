"""Dashboard pages against PostgreSQL with synthetic demo data."""

import psycopg
import pytest
from fastapi.testclient import TestClient

from radar.dashboard.app import create_app
from radar.dashboard.demo import seed

pytestmark = pytest.mark.db


@pytest.fixture
def demo_url(db_url: str) -> str:
    with psycopg.connect(db_url, autocommit=True) as conn:
        seed(conn)
    return db_url


def test_pages_render_the_demo_data(demo_url: str) -> None:
    client = TestClient(create_app(demo_url))
    home = client.get("/")
    assert home.status_code == 200
    assert "Nordlicht Analytics GmbH" in home.text and "Video-Interview" in home.text
    assert "NEU" in home.text  # mails of the last 24 hours
    # The wish list has its own sheet tab; its deadline still shows under "Als Nächstes".
    assert 'data-text="mühlbach' not in home.text
    assert 'data-text="mühlbach' in client.get("/?tab=geplant").text
    assert "Bewerbungsmails ohne Zuordnung (1)" in home.text

    app_id = home.text.split('data-href="/bewerbung/')[1].split('"')[0]
    detail = client.get(f"/bewerbung/{app_id}")
    assert detail.status_code == 200 and "Verlauf" in detail.text
    assert client.get("/bewerbung/999999").status_code == 404

    jobs = client.get("/stellen")
    assert "Praktikum Data Science" in jobs.text
    assert "Werkstudent Data (Vollzeit)" not in jobs.text  # violates a wish
    assert "Werkstudent Data (Vollzeit)" in client.get("/stellen?alle=true").text
    assert "Interview" in jobs.text  # the linked application shows its status


def test_password_protects_every_page_but_health(demo_url: str) -> None:
    client = TestClient(create_app(demo_url, password="geheim"))  # noqa: S106 - test value
    assert client.get("/").status_code == 401
    assert client.get("/stellen").status_code == 401
    assert client.get("/", auth=("x", "falsch")).status_code == 401
    assert client.get("/", auth=("x", "geheim")).status_code == 200
    assert client.get("/health").status_code == 200


def test_session_is_read_only(demo_url: str) -> None:
    with (
        psycopg.connect(
            demo_url, autocommit=True, options="-c default_transaction_read_only=on"
        ) as conn,
        pytest.raises(psycopg.errors.ReadOnlySqlTransaction),
    ):
        conn.execute("DELETE FROM applications")


def test_demo_refuses_a_database_with_applications(demo_url: str) -> None:
    with psycopg.connect(demo_url, autocommit=True) as conn, pytest.raises(RuntimeError):
        seed(conn)


def _token(page: str) -> str:
    return page.split('name="csrf" value="')[1].split('"')[0]


def test_enter_and_correct_an_application(demo_url: str) -> None:
    client = TestClient(create_app(demo_url))
    token = _token(client.get("/neu").text)
    form = {
        "csrf": token,
        "firma": "Testfirma Köln",
        "stelle": "Praktikum Data",
        "status": "beworben",
        "beworben": "2027-01-04",
        "link": "https://example.com/x",
    }

    saved = client.post("/neu", data=form, follow_redirects=False)
    assert saved.status_code == 303
    detail = client.get(saved.headers["location"])
    assert "Testfirma Köln" in detail.text and "Von dir eingetragen" in detail.text

    app_id = saved.headers["location"].rsplit("/", 1)[1]
    changed = client.post(
        f"/bewerbung/{app_id}/status",
        data={"csrf": token, "status": "interview_einladung", "notiz": "Anruf"},
        follow_redirects=False,
    )
    assert changed.status_code == 303
    page = client.get(f"/bewerbung/{app_id}").text
    assert "Anruf" in page

    edited = client.post(
        f"/bewerbung/{app_id}/bearbeiten",
        data={**form, "stelle": "Praktikum Data Science", "status": "interview_einladung"},
        follow_redirects=False,
    )
    assert edited.status_code == 303
    assert "Praktikum Data Science" in client.get(f"/bewerbung/{app_id}").text
    # An entry of yours cannot be deleted in the dashboard.
    assert client.post(f"/bewerbung/{app_id}/loeschen", data={"csrf": token}).status_code == 409


def test_form_errors_are_shown_and_nothing_is_saved(demo_url: str) -> None:
    client = TestClient(create_app(demo_url))
    token = _token(client.get("/neu").text)
    bad = client.post(
        "/neu",
        data={"csrf": token, "firma": "", "status": "beworben", "link": "javascript:alert(1)"},
    )
    assert bad.status_code == 422
    assert "Firma fehlt." in bad.text and "Link muss mit https://" in bad.text
    with psycopg.connect(demo_url) as conn:
        bad_links = "SELECT count(*) FROM applications WHERE link LIKE 'javascript%'"
        assert conn.execute(bad_links).fetchone() == (0,)


def test_forms_reject_other_sites_and_missing_tokens(demo_url: str) -> None:
    client = TestClient(create_app(demo_url))
    token = _token(client.get("/neu").text)
    data = {"csrf": token, "firma": "X", "status": "beworben"}
    foreign = client.post("/neu", data=data, headers={"origin": "https://evil.example"})
    assert foreign.status_code == 403
    assert client.post("/neu", data={**data, "csrf": "wrong"}).status_code == 403
    protected = TestClient(create_app(demo_url, password="geheim"))  # noqa: S106 - test value
    assert protected.post("/neu", data=data).status_code == 401


def test_delete_only_applications_created_by_a_mail(demo_url: str) -> None:
    client = TestClient(create_app(demo_url))
    home = client.get("/").text
    assert 'title="Automatisch aus einer Mail angelegt"' in home
    with psycopg.connect(demo_url) as conn:
        row = conn.execute("SELECT id FROM applications WHERE created_by = 'mail'").fetchone()
    assert row is not None
    page = client.get(f"/bewerbung/{row[0]}").text
    assert "Falsch erkannt: löschen" in page
    gone = client.post(
        f"/bewerbung/{row[0]}/loeschen", data={"csrf": _token(page)}, follow_redirects=False
    )
    assert gone.status_code == 303
    assert client.get(f"/bewerbung/{row[0]}").status_code == 404
