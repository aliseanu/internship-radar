"""Cheap, rule-based relevance filter applied before any detail request.

Only postings whose title looks like an internship, working-student, thesis or entry-level role
are kept. Filtering on the title first means fewer detail requests to the career sites and less
data to store. The LLM later classifies the remaining postings precisely (M3).
"""

import re
from functools import lru_cache
from pathlib import Path

import yaml

from radar.settings import get_settings

# German keywords are matched as substrings because German forms compounds
# ("Pflichtpraktikum", "Werkstudent*in", "Masterarbeit").
_GERMAN_SUBSTRINGS = (
    "praktik",  # Praktikum, Praktikant, Praktikant*in, Pflichtpraktikum
    "werkstudent",
    "abschlussarbeit",
    "masterarbeit",
    "bachelorarbeit",
    "absolvent",
    "berufseinst",  # Berufseinsteiger, Berufseinstieg
    "trainee",
)

# English keywords need word boundaries: "intern" must not match "internal" or "international".
_ENGLISH_RE = re.compile(
    r"\b("
    r"interns?|internships?|working\s+student|student\s+(assistant|worker|job)|"
    r"thesis|graduate|new\s+grad|entry[\s-]level|apprentice(ship)?"
    r")\b",
    re.IGNORECASE,
)

# Seniority words that never describe a student role ("Senior Manager, Graduate Programs").
# Deliberately short: "Manager" or "Lead" also appear in valid titles such as
# "Praktikum Product Manager" or "Intern - Lead Generation".
_EXCLUDE_RE = re.compile(r"\b(senior|sr|principal|director|head\s+of|vice\s+president)\b", re.I)


def load_focus_exclusions(path: Path) -> tuple[str, ...]:
    """Words from config/focus.yaml that put a title outside the project's focus."""
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return tuple(str(w).casefold() for w in data.get("exclude_title_words", []))


@lru_cache
def _default_focus_exclusions() -> tuple[str, ...]:
    path = get_settings().config_dir / "focus.yaml"
    return load_focus_exclusions(path) if path.exists() else ()


def is_relevant_title(title: str, focus_exclusions: tuple[str, ...] | None = None) -> bool:
    """True if the title suggests a student / entry-level role within the project's focus."""
    lowered = title.casefold()
    if _EXCLUDE_RE.search(title):
        return False
    exclusions = _default_focus_exclusions() if focus_exclusions is None else focus_exclusions
    if any(word in lowered for word in exclusions):
        return False
    return any(s in lowered for s in _GERMAN_SUBSTRINGS) or bool(_ENGLISH_RE.search(title))
