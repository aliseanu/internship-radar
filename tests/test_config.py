from pathlib import Path

import pytest
from pydantic import ValidationError

from radar.config import EightfoldConfig, WorkdayConfig, load_companies
from radar.settings import PROJECT_ROOT


def test_project_companies_file_is_valid() -> None:
    companies = load_companies(PROJECT_ROOT / "config" / "companies.yaml")
    by_slug = {c.slug: c for c in companies}
    assert by_slug["vodafone"].source_type == "eightfold"
    assert isinstance(by_slug["vodafone"].source, EightfoldConfig)
    salesforce = by_slug["salesforce"].source
    assert isinstance(salesforce, WorkdayConfig)
    assert salesforce.base_url == "https://salesforce.wd12.myworkdayjobs.com"
    # Excluded for legal reasons, with the reason documented.
    assert not by_slug["nvidia"].active
    assert "scrapers" in (by_slug["nvidia"].excluded_reason or "")


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "companies.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_unknown_field_is_rejected(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        "companies:\n  - {slug: a, name: A, source: {source_type: greenhouse, board_tokn: a}}\n",
    )
    with pytest.raises(ValidationError):
        load_companies(path)


def test_inactive_company_needs_reason(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        "companies:\n  - {slug: a, name: A, active: false,\n"
        "     source: {source_type: greenhouse, board_token: a}}\n",
    )
    with pytest.raises(ValidationError, match="excluded_reason"):
        load_companies(path)


def test_duplicate_slugs_are_rejected(tmp_path: Path) -> None:
    entry = "  - {slug: a, name: A, source: {source_type: greenhouse, board_token: a}}\n"
    with pytest.raises(ValidationError, match="duplicate"):
        load_companies(write(tmp_path, "companies:\n" + entry + entry))
