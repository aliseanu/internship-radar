from pathlib import Path

import pytest

from radar.skills import Taxonomy, load_taxonomy, normalize_key


@pytest.fixture(scope="module")
def taxonomy() -> Taxonomy:
    return load_taxonomy()


def test_real_taxonomy_loads_without_alias_conflicts(taxonomy: Taxonomy) -> None:
    assert len(taxonomy.categories) > 50
    assert set(taxonomy.categories.values()) <= {
        "programming", "data", "ai_ml", "cloud_devops", "software", "tools", "business",
        "field_of_study", "language",
    }  # fmt: skip


@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        ("Postgres", "PostgreSQL"),
        ("  python ", "Python"),
        ("MS Excel", "Excel"),
        ("Deutsch", "German"),
        ("Machine Learning.", "Machine Learning"),
        ("GCP", "Google Cloud"),
    ],
)
def test_aliases_map_to_canonical_name(taxonomy: Taxonomy, raw: str, canonical: str) -> None:
    assert taxonomy.lookup(raw) == canonical


def test_combined_string_is_split_only_if_every_part_is_known(taxonomy: Taxonomy) -> None:
    assert taxonomy.map_one("Python/SQL") == (["Python", "SQL"], None)
    assert taxonomy.map_one("Docker & Kubernetes") == (["Docker", "Kubernetes"], None)
    assert taxonomy.map_one("Python and Quantum Basket Weaving") == (
        [],
        "python and quantum basket weaving",
    )


def test_map_many_deduplicates_and_collects_unmapped(taxonomy: Taxonomy) -> None:
    result = taxonomy.map_many(["SQL", "sql", "Postgres", "Underwater Hockey"])
    assert result.canonical == ["SQL", "PostgreSQL"]
    assert result.unmapped == ["underwater hockey"]


def test_normalize_key() -> None:
    assert normalize_key("  Power   BI ") == "power bi"


def test_conflicting_alias_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "skills.yaml"
    path.write_text(
        "skills:\n  A: {category: x, aliases: [same]}\n  B: {category: x, aliases: [same]}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="same"):
        load_taxonomy(path)
