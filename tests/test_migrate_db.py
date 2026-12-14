"""Migration runner and schema against a real PostgreSQL database."""

from pathlib import Path

import psycopg
import pytest

from radar.db.migrate import MigrationError, migrate, migration_status

pytestmark = pytest.mark.db

EXPECTED_TABLES = {
    "schema_migrations",
    "companies",
    "jobs",
    "job_versions",
    "job_locations",
    "skills",
    "skill_aliases",
    "unmapped_skills",
    "job_enrichment",
    "job_skills",
    "profile_matches",
    "runs",
    "run_sources",
}


def table_names(url: str) -> set[str]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
        ).fetchall()
    return {r[0] for r in rows}


def test_migrate_creates_schema(empty_database_url: str, migrations_dir: Path) -> None:
    applied = migrate(empty_database_url, migrations_dir)
    assert applied[0].version == "0001"
    assert table_names(empty_database_url) >= EXPECTED_TABLES


def test_migrate_is_idempotent(empty_database_url: str, migrations_dir: Path) -> None:
    migrate(empty_database_url, migrations_dir)
    assert migrate(empty_database_url, migrations_dir) == []
    assert all(applied for _, applied in migration_status(empty_database_url, migrations_dir))


def test_failed_migration_is_rolled_back(empty_database_url: str, tmp_path: Path) -> None:
    (tmp_path / "0001_ok.sql").write_text("CREATE TABLE a (id int);", encoding="utf-8")
    (tmp_path / "0002_broken.sql").write_text(
        "CREATE TABLE b (id int); SELECT * FROM does_not_exist;", encoding="utf-8"
    )
    with pytest.raises(psycopg.errors.UndefinedTable):
        migrate(empty_database_url, tmp_path)
    tables = table_names(empty_database_url)
    assert "a" in tables
    assert "b" not in tables  # the whole failing file was rolled back
    status = dict((m.version, ok) for m, ok in migration_status(empty_database_url, tmp_path))
    assert status == {"0001": True, "0002": False}


def test_edited_migration_is_rejected(empty_database_url: str, tmp_path: Path) -> None:
    path = tmp_path / "0001_ok.sql"
    path.write_text("CREATE TABLE a (id int);", encoding="utf-8")
    migrate(empty_database_url, tmp_path)
    path.write_text("CREATE TABLE a (id bigint);", encoding="utf-8")
    with pytest.raises(MigrationError):
        migrate(empty_database_url, tmp_path)


def test_schema_constraints(empty_database_url: str, migrations_dir: Path) -> None:
    """A few smoke checks that the main constraints really exist."""
    migrate(empty_database_url, migrations_dir)
    with psycopg.connect(empty_database_url, autocommit=True) as conn:
        company_id = conn.execute(
            "INSERT INTO companies (slug, name, source_type) "
            "VALUES ('acme', 'ACME', 'greenhouse') RETURNING id"
        ).fetchone()[0]  # type: ignore[index]
        conn.execute(
            "INSERT INTO jobs (company_id, external_id, title, url) "
            "VALUES (%s, '1', 'Intern', 'u')",
            (company_id,),
        )
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute(
                "INSERT INTO jobs (company_id, external_id, title, url) "
                "VALUES (%s, '1', 'Dup', 'u')",
                (company_id,),
            )
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "INSERT INTO companies (slug, name, source_type) VALUES ('x', 'X', 'myspace')"
            )
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("INSERT INTO skill_aliases (alias, skill_id) VALUES ('Python', 1)")
