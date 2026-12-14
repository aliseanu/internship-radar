from datetime import date
from typing import Any

import pytest
from pydantic import ValidationError

from radar.llm.prompts import PostingInput, build_user_prompt
from radar.llm.schema import EXTRACTION_JSON_SCHEMA, Extraction


def answer(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "job_kind": "internship",
        "topic": "data",
        "start_date": "2027-03-01",
        "start_asap": False,
        "duration_months_min": 6,
        "duration_months_max": 6,
        "deadline": "",
        "language": "de",
        "remote": "hybrid",
        "skills_must": ["Python", "SQL"],
        "skills_nice": ["Power BI"],
    }
    base.update(overrides)
    return base


def test_json_schema_and_pydantic_model_have_the_same_fields() -> None:
    assert set(EXTRACTION_JSON_SCHEMA["required"]) == set(Extraction.model_fields)
    assert set(EXTRACTION_JSON_SCHEMA["properties"]) == set(Extraction.model_fields)


def test_valid_answer() -> None:
    e = Extraction.model_validate(answer())
    assert e.start_date == date(2027, 3, 1)
    assert e.deadline is None
    assert e.skills_must == ["Python", "SQL"]


def test_sentinels_become_none() -> None:
    e = Extraction.model_validate(
        answer(start_date="", duration_months_min=0, duration_months_max=0, deadline="unknown")
    )
    assert (e.start_date, e.duration_months_min, e.duration_months_max, e.deadline) == (
        None,
        None,
        None,
        None,
    )


def test_month_only_start_is_first_of_month() -> None:
    assert Extraction.model_validate(answer(start_date="2027-04")).start_date == date(2027, 4, 1)


def test_swapped_duration_is_fixed() -> None:
    e = Extraction.model_validate(answer(duration_months_min=6, duration_months_max=3))
    assert (e.duration_months_min, e.duration_months_max) == (3, 6)


def test_must_skill_is_removed_from_nice_and_duplicates_dropped() -> None:
    e = Extraction.model_validate(
        answer(skills_must=["SQL", " sql ", ""], skills_nice=["sql", "Tableau"])
    )
    assert e.skills_must == ["SQL"]
    assert e.skills_nice == ["Tableau"]


@pytest.mark.parametrize(
    "bad", [{"job_kind": "freelance"}, {"remote": "sometimes"}, {"language": "German"}]
)
def test_values_outside_the_enums_are_rejected(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Extraction.model_validate(answer(**bad))


def test_user_prompt_marks_and_truncates_the_posting_text() -> None:
    prompt = build_user_prompt(
        PostingInput("Praktikum", "ACME", ["Köln"], date(2026, 12, 1), "x" * 5000), max_chars=1000
    )
    assert "Reference date: 2026-12-01" in prompt
    assert "<posting>" in prompt and "[... truncated]" in prompt
    assert len(prompt) < 1300
