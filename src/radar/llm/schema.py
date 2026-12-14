"""What the LLM must return, and how its answer is checked and cleaned.

Two layers on purpose:

* `EXTRACTION_JSON_SCHEMA` is deliberately simple (no null, no anyOf): every field is required
  and "unknown" is expressed by an empty string, 0 or "unknown". Such a schema works the same way
  with Gemini and Ollama.
* `Extraction` (Pydantic) validates the answer again in our own code and converts the sentinel
  values to `None`. We never trust that a provider enforced the schema.
"""

import re
from datetime import date
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

JobKind = Literal["internship", "working_student", "thesis", "entry_level", "other"]
Topic = Literal[
    "ai", "data", "consulting", "software", "cloud", "security", "hardware", "product",
    "business", "other",
]  # fmt: skip
Remote = Literal["onsite", "hybrid", "remote", "unknown"]
Language = Literal["de", "en", "other"]

JOB_KINDS: tuple[str, ...] = get_args(JobKind)
TOPICS: tuple[str, ...] = get_args(Topic)
REMOTES: tuple[str, ...] = get_args(Remote)
LANGUAGES: tuple[str, ...] = get_args(Language)

MAX_SKILLS = 25
_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


EXTRACTION_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "job_kind": {"type": "string", "enum": list(JOB_KINDS)},
        "topic": {"type": "string", "enum": list(TOPICS)},
        "start_date": {"type": "string"},
        "start_asap": {"type": "boolean"},
        "duration_months_min": {"type": "integer"},
        "duration_months_max": {"type": "integer"},
        "deadline": {"type": "string"},
        "language": {"type": "string", "enum": list(LANGUAGES)},
        "remote": {"type": "string", "enum": list(REMOTES)},
        "skills_must": {"type": "array", "items": {"type": "string"}},
        "skills_nice": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "job_kind", "topic", "start_date", "start_asap", "duration_months_min",
        "duration_months_max", "deadline", "language", "remote", "skills_must", "skills_nice",
    ],
}  # fmt: skip


def _parse_date(value: str) -> date | None:
    """Accept YYYY-MM-DD or YYYY-MM (-> first day of month); anything else means unknown."""
    value = value.strip()
    if not value:
        return None
    month = _MONTH_RE.match(value)
    try:
        if month:
            return date(int(month.group(1)), int(month.group(2)), 1)
        return date.fromisoformat(value)
    except ValueError:
        return None


def _clean_skills(values: list[str]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for value in values:
        text = " ".join(value.split())[:80]
        if text and text.lower() not in seen:
            seen.add(text.lower())
            cleaned.append(text)
    return cleaned[:MAX_SKILLS]


class Extraction(BaseModel):
    """Validated, cleaned enrichment of one posting."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    job_kind: JobKind
    topic: Topic
    start_date: date | None = None
    start_asap: bool = False
    duration_months_min: int | None = Field(default=None, ge=1, le=60)
    duration_months_max: int | None = Field(default=None, ge=1, le=60)
    deadline: date | None = None
    language: Language
    remote: Remote
    skills_must: list[str] = Field(default_factory=list)
    skills_nice: list[str] = Field(default_factory=list)

    @field_validator("start_date", "deadline", mode="before")
    @classmethod
    def _dates(cls, value: object) -> object:
        return _parse_date(value) if isinstance(value, str) else value

    @field_validator("duration_months_min", "duration_months_max", mode="before")
    @classmethod
    def _durations(cls, value: object) -> object:
        # 0 (or a negative / absurd number) is the "not stated" sentinel.
        if isinstance(value, int | float) and not 1 <= value <= 60:
            return None
        return value

    @field_validator("skills_must", "skills_nice")
    @classmethod
    def _skills(cls, value: list[str]) -> list[str]:
        return _clean_skills(value)

    @model_validator(mode="after")
    def _consistent(self) -> "Extraction":
        lo, hi = self.duration_months_min, self.duration_months_max
        if lo is not None and hi is not None and hi < lo:
            object.__setattr__(self, "duration_months_min", hi)
            object.__setattr__(self, "duration_months_max", lo)
        # A skill listed as must-have is not also a nice-to-have.
        must = {s.lower() for s in self.skills_must}
        object.__setattr__(
            self, "skills_nice", [s for s in self.skills_nice if s.lower() not in must]
        )
        return self
