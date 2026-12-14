"""Cheap, rule-based relevance filter applied before any detail request.

Only postings whose title looks like an internship, working-student, thesis or entry-level role
are kept. Filtering on the title first means fewer detail requests to the career sites and less
data to store. The LLM later classifies the remaining postings precisely (M3).
"""

import re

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


def is_relevant_title(title: str) -> bool:
    """True if the title suggests an internship, working-student, thesis or entry-level role."""
    lowered = title.casefold()
    if _EXCLUDE_RE.search(title):
        return False
    return any(s in lowered for s in _GERMAN_SUBSTRINGS) or bool(_ENGLISH_RE.search(title))
