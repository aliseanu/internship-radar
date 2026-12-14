"""Every analytical query in sql/queries/ must run against the current schema."""

from pathlib import Path

import psycopg
import pytest

from radar.settings import PROJECT_ROOT

pytestmark = pytest.mark.db

QUERY_FILES = sorted((PROJECT_ROOT / "sql" / "queries").glob("*.sql"))


@pytest.mark.parametrize("path", QUERY_FILES, ids=lambda p: p.stem)
def test_query_runs(db_url: str, path: Path) -> None:
    with psycopg.connect(db_url) as conn:
        conn.execute(path.read_text(encoding="utf-8").encode("utf-8")).fetchall()
