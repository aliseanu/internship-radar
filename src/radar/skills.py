"""Skill taxonomy: map free-text skill names from the LLM to canonical names."""

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from radar.settings import get_settings

_SPACES_RE = re.compile(r"\s+")
# Separators that often join two skills in one string: "Python/SQL", "Docker & Kubernetes".
_SPLIT_RE = re.compile(r"\s*(?:/|,|;|&|\+|\band\b|\bund\b)\s*", re.IGNORECASE)


def normalize_key(name: str) -> str:
    """Lower-case, collapse whitespace and strip surrounding punctuation."""
    return _SPACES_RE.sub(" ", name).strip().strip(".:-()").strip().lower()


class SkillEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str
    aliases: list[str] = Field(default_factory=list)


class SkillsFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    skills: dict[str, SkillEntry]


@dataclass(frozen=True)
class SkillMapping:
    """Result of mapping a list of raw skill names."""

    canonical: list[str] = field(default_factory=list)
    unmapped: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Taxonomy:
    categories: dict[str, str]  # canonical name -> category
    by_alias: dict[str, str]  # normalized alias (incl. canonical name) -> canonical name

    def lookup(self, raw: str) -> str | None:
        return self.by_alias.get(normalize_key(raw))

    def map_one(self, raw: str) -> tuple[list[str], str | None]:
        """Return (canonical names, unmapped key or None) for one raw skill string.

        "Python/SQL" is split only if *every* part is known; otherwise the whole string counts
        as one unknown skill, so nothing is guessed.
        """
        key = normalize_key(raw)
        if not key:
            return [], None
        direct = self.by_alias.get(key)
        if direct:
            return [direct], None
        parts = [p for p in (normalize_key(x) for x in _SPLIT_RE.split(key)) if p]
        if len(parts) > 1 and all(p in self.by_alias for p in parts):
            return [self.by_alias[p] for p in parts], None
        return [], key

    def map_many(self, raws: list[str]) -> SkillMapping:
        canonical: list[str] = []
        unmapped: list[str] = []
        for raw in raws:
            names, unknown = self.map_one(raw)
            canonical.extend(n for n in names if n not in canonical)
            if unknown and unknown not in unmapped:
                unmapped.append(unknown)
        return SkillMapping(canonical, unmapped)


def load_taxonomy(path: Path | None = None) -> Taxonomy:
    path = path or get_settings().config_dir / "skills.yaml"
    parsed = SkillsFile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    categories: dict[str, str] = {}
    by_alias: dict[str, str] = {}
    for name, entry in parsed.skills.items():
        categories[name] = entry.category
        for alias in [name, *entry.aliases]:
            key = normalize_key(alias)
            other = by_alias.get(key)
            if other is not None and other != name:
                raise ValueError(f"alias {alias!r} is used by both {other!r} and {name!r}")
            by_alias[key] = name
    return Taxonomy(categories, by_alias)
