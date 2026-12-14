from pathlib import Path
from typing import Any

import pytest

from radar.config import load_companies
from radar.evaluation import (
    SCALAR_FIELDS,
    evaluate,
    format_report,
    load_cases,
    load_responses,
    responses_path,
    save_responses,
)
from radar.settings import PROJECT_ROOT
from radar.skills import Taxonomy, load_taxonomy

EVAL_DIR = PROJECT_ROOT / "eval"


@pytest.fixture(scope="module")
def taxonomy() -> Taxonomy:
    return load_taxonomy()


def test_cases_file_is_consistent(taxonomy: Taxonomy) -> None:
    cases = load_cases(EVAL_DIR / "cases.yaml")
    assert len(cases) >= 15
    assert len({c.key for c in cases}) == len(cases)
    slugs = {c.slug for c in load_companies(PROJECT_ROOT / "config" / "companies.yaml")}
    for case in cases:
        assert case.company in slugs
        # Every expected skill must be a canonical name, otherwise it could never be matched.
        assert case.skills_must | case.skills_nice <= set(taxonomy.categories), case.key


def write_cases(tmp_path: Path) -> Path:
    path = tmp_path / "cases.yaml"
    path.write_text(
        """
cases:
  - key: acme/1
    title: Praktikum
    job_kind: internship
    topic: [data, ai]
    start_date: "2027-03-01"
    start_asap: false
    duration_months_min: 6
    duration_months_max: 6
    deadline: null
    language: de
    remote: hybrid
    skills_must: [Python, SQL]
    skills_nice: [Tableau]
""",
        encoding="utf-8",
    )
    return path


def answer(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "job_kind": "internship", "topic": "ai", "start_date": "2027-03", "start_asap": False,
        "duration_months_min": 6, "duration_months_max": 6, "deadline": "", "language": "de",
        "remote": "onsite", "skills_must": ["Python", "Tableau"], "skills_nice": ["Excel"],
    }  # fmt: skip
    base.update(overrides)
    return base


def test_scoring(tmp_path: Path, taxonomy: Taxonomy) -> None:
    cases = load_cases(write_cases(tmp_path))
    report = evaluate(cases, {"acme/1": answer()}, taxonomy, "fake")
    assert report.fields["topic"].correct == 1  # "ai" is one of the accepted values
    assert report.fields["start_date"].correct == 1  # "2027-03" -> 2027-03-01
    assert report.fields["remote"].correct == 0
    # found Python, Tableau, Excel; expected Python, SQL, Tableau -> tp 2, fp 1, fn 1
    assert (report.skills_tp, report.skills_fp, report.skills_fn) == (2, 1, 1)
    assert report.requirement_accuracy == 0.5  # Tableau was labelled must instead of nice
    assert "remote" in format_report(report)


def test_missing_or_invalid_answer_counts_as_wrong(tmp_path: Path, taxonomy: Taxonomy) -> None:
    cases = load_cases(write_cases(tmp_path))
    report = evaluate(cases, {"acme/1": answer(job_kind="freelance")}, taxonomy, "fake")
    assert report.invalid == ["acme/1"]
    assert all(report.fields[f].correct == 0 for f in SCALAR_FIELDS)
    assert report.skills_fn == 3


def test_responses_roundtrip(tmp_path: Path) -> None:
    path = responses_path(tmp_path, "gemini:some/model")
    assert path.name == "gemini__some_model.json"
    save_responses(path, "gemini:some/model", 1, {"b/2": {"x": 1}, "a/1": {"y": 2}})
    assert load_responses(path) == ("gemini:some/model", {"a/1": {"y": 2}, "b/2": {"x": 1}})


@pytest.mark.parametrize("path", sorted((EVAL_DIR / "responses").glob("*.json")), ids=str)
def test_recorded_responses_can_be_scored(path: Path, taxonomy: Taxonomy) -> None:
    model, responses = load_responses(path)
    report = evaluate(load_cases(EVAL_DIR / "cases.yaml"), responses, taxonomy, model)
    assert report.cases >= 15
