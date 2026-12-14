"""Shared pytest fixtures.

Database tests run against a real PostgreSQL server given by ``TEST_DATABASE_URL``. Every test
that needs a database gets its own freshly created, uniquely named database which is dropped
afterwards, so tests never touch real data and never depend on each other.
"""

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from radar.settings import PROJECT_ROOT, Settings


def _admin_url() -> str | None:
    return os.environ.get("TEST_DATABASE_URL") or Settings().test_database_url or None


@pytest.fixture
def empty_database_url() -> Iterator[str]:
    """URL of a new, empty PostgreSQL database that is dropped after the test."""
    admin_url = _admin_url()
    if admin_url is None:
        pytest.skip("TEST_DATABASE_URL is not set")
    name = f"radar_test_{uuid.uuid4().hex[:12]}"
    try:
        admin = psycopg.connect(admin_url, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")
    with admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            yield make_conninfo(admin_url, dbname=name)
        finally:
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )


@pytest.fixture
def migrations_dir() -> Path:
    return PROJECT_ROOT / "sql" / "migrations"


@pytest.fixture
def db_url(empty_database_url: str, migrations_dir: Path) -> str:
    """URL of a fresh database with all migrations applied."""
    from radar.db.migrate import migrate

    migrate(empty_database_url, migrations_dir)
    return empty_database_url
