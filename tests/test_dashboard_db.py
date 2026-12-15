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
