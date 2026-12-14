"""Minimal SQL migration runner.

Migrations are plain ``NNNN_description.sql`` files. Each file runs in its own transaction and is
recorded in ``schema_migrations`` together with a SHA-256 checksum. If an applied file is edited
afterwards, the runner refuses to continue: schema changes must go into a new migration.

A PostgreSQL advisory lock prevents two processes (e.g. a cron job and a manual run) from
migrating at the same time.
"""

import hashlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg

log = logging.getLogger(__name__)

MIGRATION_FILE_RE = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
ADVISORY_LOCK_KEY = 7_041_998  # arbitrary constant, identifies this project's migration lock

BOOTSTRAP_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     text        PRIMARY KEY,
    filename    text        NOT NULL,
    checksum    text        NOT NULL,
    applied_at  timestamptz NOT NULL DEFAULT now()
)
"""


class MigrationError(RuntimeError):
    """Raised when the migration files and the database disagree."""


@dataclass(frozen=True)
class Migration:
    version: str
    path: Path
    checksum: str

    @property
    def filename(self) -> str:
        return self.path.name

    def read_sql(self) -> str:
        return self.path.read_text(encoding="utf-8")


def discover_migrations(directory: Path) -> list[Migration]:
    """Return all migration files in ``directory`` sorted by version.

    Raises ``MigrationError`` for badly named ``.sql`` files or duplicate version numbers, so a
    typo never silently skips a migration.
    """
    migrations: dict[str, Migration] = {}
    for path in sorted(directory.glob("*.sql")):
        match = MIGRATION_FILE_RE.match(path.name)
        if match is None:
            raise MigrationError(
                f"Invalid migration filename {path.name!r}; expected NNNN_description.sql"
            )
        version = match.group(1)
        if version in migrations:
            raise MigrationError(
                f"Duplicate migration version {version}: "
                f"{migrations[version].filename} and {path.name}"
            )
        # Normalise line endings so the checksum is identical on Windows and Linux checkouts.
        content = path.read_bytes().replace(b"\r\n", b"\n")
        migrations[version] = Migration(version, path, hashlib.sha256(content).hexdigest())
    return [migrations[v] for v in sorted(migrations)]


def applied_migrations(conn: psycopg.Connection[Any]) -> dict[str, str]:
    """Return ``{version: checksum}`` of migrations already recorded in the database."""
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('schema_migrations') IS NOT NULL")
        row = cur.fetchone()
        if row is None or not row[0]:
            return {}
        cur.execute("SELECT version, checksum FROM schema_migrations ORDER BY version")
        return {str(r[0]): str(r[1]) for r in cur.fetchall()}


def pending_migrations(available: list[Migration], applied: dict[str, str]) -> list[Migration]:
    """Validate applied migrations against the files and return those still to apply."""
    by_version = {m.version: m for m in available}
    for version, checksum in applied.items():
        migration = by_version.get(version)
        if migration is None:
            raise MigrationError(
                f"Migration {version} is recorded in the database but its file is missing"
            )
        if migration.checksum != checksum:
            raise MigrationError(
                f"Migration {migration.filename} was modified after it was applied; "
                "create a new migration instead of editing an applied one"
            )
    return [m for m in available if m.version not in applied]


def migrate(url: str, directory: Path) -> list[Migration]:
    """Apply all pending migrations and return the ones that were applied."""
    available = discover_migrations(directory)
    # autocommit=True: every `conn.transaction()` block below is a real, separate transaction.
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (ADVISORY_LOCK_KEY,))
        try:
            conn.execute(BOOTSTRAP_SQL)
            todo = pending_migrations(available, applied_migrations(conn))
            for migration in todo:
                log.info("Applying migration %s", migration.filename)
                with conn.transaction():
                    # Passed as bytes: the file is trusted project code, not user input.
                    conn.execute(migration.read_sql().encode("utf-8"))
                    conn.execute(
                        "INSERT INTO schema_migrations (version, filename, checksum) "
                        "VALUES (%s, %s, %s)",
                        (migration.version, migration.filename, migration.checksum),
                    )
            return todo
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (ADVISORY_LOCK_KEY,))


def migration_status(url: str, directory: Path) -> list[tuple[Migration, bool]]:
    """Return every migration file together with whether it has been applied."""
    available = discover_migrations(directory)
    with psycopg.connect(url) as conn:
        applied = applied_migrations(conn)
    pending_migrations(available, applied)  # validates checksums
    return [(m, m.version in applied) for m in available]
