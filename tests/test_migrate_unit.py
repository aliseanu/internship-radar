"""Migration runner logic that does not need a database."""

from pathlib import Path

import pytest

from radar.db.migrate import MigrationError, discover_migrations, pending_migrations


def write(directory: Path, name: str, content: str = "SELECT 1;\n") -> None:
    (directory / name).write_text(content, encoding="utf-8")


def test_discover_sorts_by_version(tmp_path: Path) -> None:
    write(tmp_path, "0002_second.sql")
    write(tmp_path, "0001_first.sql")
    assert [m.version for m in discover_migrations(tmp_path)] == ["0001", "0002"]


def test_discover_rejects_bad_filename(tmp_path: Path) -> None:
    write(tmp_path, "1_missing_padding.sql")
    with pytest.raises(MigrationError, match="Invalid migration filename"):
        discover_migrations(tmp_path)


def test_discover_rejects_duplicate_version(tmp_path: Path) -> None:
    write(tmp_path, "0001_a.sql")
    write(tmp_path, "0001_b.sql")
    with pytest.raises(MigrationError, match="Duplicate migration version"):
        discover_migrations(tmp_path)


def test_checksum_ignores_line_endings(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "0001_x.sql").write_bytes(b"SELECT 1;\nSELECT 2;\n")
    (tmp_path / "b" / "0001_x.sql").write_bytes(b"SELECT 1;\r\nSELECT 2;\r\n")
    [a] = discover_migrations(tmp_path / "a")
    [b] = discover_migrations(tmp_path / "b")
    assert a.checksum == b.checksum


def test_pending_skips_applied(tmp_path: Path) -> None:
    write(tmp_path, "0001_first.sql")
    write(tmp_path, "0002_second.sql")
    available = discover_migrations(tmp_path)
    applied = {"0001": available[0].checksum}
    assert [m.version for m in pending_migrations(available, applied)] == ["0002"]


def test_pending_detects_edited_migration(tmp_path: Path) -> None:
    write(tmp_path, "0001_first.sql")
    available = discover_migrations(tmp_path)
    with pytest.raises(MigrationError, match="modified after it was applied"):
        pending_migrations(available, {"0001": "not-the-real-checksum"})


def test_pending_detects_missing_file(tmp_path: Path) -> None:
    write(tmp_path, "0001_first.sql")
    available = discover_migrations(tmp_path)
    with pytest.raises(MigrationError, match="file is missing"):
        pending_migrations(available, {"0001": available[0].checksum, "0002": "x"})


def test_project_migrations_are_valid(migrations_dir: Path) -> None:
    migrations = discover_migrations(migrations_dir)
    assert migrations, "expected at least one migration"
    assert migrations[0].version == "0001"
