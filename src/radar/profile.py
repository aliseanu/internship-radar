"""The candidate profile: what someone wants (wishes) and what they can (skills).

The real profile lives in profile/profile.yaml, which is git-ignored and never sent to any LLM.
profile/profile.example.yaml is a public demo profile with the same structure.
"""

import hashlib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from radar.llm.schema import JobKind, Language, Topic
from radar.locations import Gazetteer, default_gazetteer
from radar.settings import PROJECT_ROOT
from radar.skills import Taxonomy

PROFILE_DIR = PROJECT_ROOT / "profile"
PRIVATE_PROFILE = PROFILE_DIR / "profile.yaml"
EXAMPLE_PROFILE = PROFILE_DIR / "profile.example.yaml"

_GERMANY_WORDS = {"germany", "deutschland", "de"}
_DEFAULT_KINDS: tuple[JobKind, ...] = ("internship", "working_student", "thesis", "entry_level")
_DEFAULT_LANGUAGES: tuple[Language, ...] = ("de", "en")


class Wishes(BaseModel):
    """Hard criteria. A posting that violates one is shown as "does not fit your wishes"."""

    model_config = ConfigDict(extra="forbid")

    job_kinds: list[JobKind] = Field(default_factory=lambda: list(_DEFAULT_KINDS))
    topics: list[Topic] = Field(default_factory=list, description="Empty = every topic.")
    start_from: date | None = None
    start_until: date | None = None
    duration_months_min: int | None = Field(default=None, ge=1, le=60)
    duration_months_max: int | None = Field(default=None, ge=1, le=60)
    locations: list[str] = Field(
        default_factory=list, description="Cities or federal states; empty = all of Germany."
    )
    remote_ok: bool = True
    languages: list[Language] = Field(default_factory=lambda: list(_DEFAULT_LANGUAGES))
    exclude_title_words: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _ranges(self) -> "Wishes":
        if self.start_from and self.start_until and self.start_until < self.start_from:
            raise ValueError("start_until is before start_from")
        lo, hi = self.duration_months_min, self.duration_months_max
        if lo and hi and hi < lo:
            raise ValueError("duration_months_max is smaller than duration_months_min")
        return self


class SkillLists(BaseModel):
    model_config = ConfigDict(extra="forbid")

    have: list[str] = Field(default_factory=list)
    learning: list[str] = Field(default_factory=list, description="Counts as half a match.")


class ProfileFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    description: str = ""
    wishes: Wishes = Field(default_factory=Wishes)
    skills: SkillLists = Field(default_factory=SkillLists)


@dataclass(frozen=True)
class Places:
    """Wished locations, resolved with the gazetteer."""

    cities: frozenset[str]
    states: frozenset[str]

    @property
    def anywhere(self) -> bool:
        return not self.cities and not self.states


@dataclass(frozen=True)
class Profile:
    id: str
    version: str  # SHA-256 of the file: matches are recomputed when the profile changes
    wishes: Wishes
    places: Places
    have: frozenset[str]  # canonical skill names
    learning: frozenset[str]
    warnings: tuple[str, ...]  # e.g. skills not in the taxonomy (ignored)


def resolve_places(names: list[str], gazetteer: Gazetteer) -> Places:
    cities: set[str] = set()
    states: set[str] = set()
    for name in names:
        key = " ".join(name.split()).casefold()
        if key in _GERMANY_WORDS:
            return Places(frozenset(), frozenset())  # all of Germany
        if key in gazetteer.city_by_alias:
            cities.add(gazetteer.city_by_alias[key][0])
        elif key in gazetteer.state_by_alias:
            states.add(gazetteer.state_by_alias[key])
        elif key in gazetteer.state_by_code:
            states.add(gazetteer.state_by_code[key])
        else:
            raise ValueError(f"unknown place {name!r}: add it to config/regions.yaml")
    return Places(frozenset(cities), frozenset(states))


def _canonical(names: list[str], taxonomy: Taxonomy, warnings: list[str]) -> frozenset[str]:
    result: set[str] = set()
    for name in names:
        canonical = taxonomy.lookup(name)
        if canonical is None:
            warnings.append(f"skill {name!r} is not in config/skills.yaml and is ignored")
        else:
            result.add(canonical)
    return frozenset(result)


def load_profile(path: Path, taxonomy: Taxonomy, gazetteer: Gazetteer | None = None) -> Profile:
    raw = path.read_bytes()
    parsed = ProfileFile.model_validate(yaml.safe_load(raw.decode("utf-8")))
    warnings: list[str] = []
    have = _canonical(parsed.skills.have, taxonomy, warnings)
    learning = _canonical(parsed.skills.learning, taxonomy, warnings) - have
    return Profile(
        id=parsed.id,
        version=hashlib.sha256(raw).hexdigest()[:16],
        wishes=parsed.wishes,
        places=resolve_places(parsed.wishes.locations, gazetteer or default_gazetteer()),
        have=have,
        learning=learning,
        warnings=tuple(warnings),
    )


def default_profile_path() -> Path:
    """The private profile if it exists, otherwise the public demo profile."""
    return PRIVATE_PROFILE if PRIVATE_PROFILE.exists() else EXAMPLE_PROFILE
