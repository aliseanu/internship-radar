"""Rule-based, explainable matching of one posting against a profile.

Two separate questions, answered separately:

1. **Does the posting fit the wishes?** (kind, topic, start, duration, place, language, title
   words) Every violated wish is listed by name. Unknown values (e.g. no start date in the text)
   never count as a violation, they are only mentioned.
2. **How well do the skills fit?** Required skills weigh 75 %, optional skills 25 %. A skill the
   candidate is learning counts half. Fields of study are alternatives ("Computer Science,
   Business Informatics or Mathematics"): having one of them satisfies the requirement.
   Spoken languages are not part of the score (almost every posting asks for German or English
   and would look like a good fit); a required language the candidate lacks is a violated wish.

No LLM is involved: the same input always gives the same result, and every rating comes with the
reasons behind it.
"""

from dataclasses import dataclass, field
from datetime import date

from radar.profile import Profile

FIELD_OF_STUDY = "field_of_study"
SPOKEN_LANGUAGE = "language"
MUST_WEIGHT = 0.75
STRONG_FROM = 0.75
PARTIAL_FROM = 0.5


@dataclass(frozen=True)
class JobLocation:
    city: str | None
    state: str | None
    country: str | None


@dataclass(frozen=True)
class JobFacts:
    """Everything the matcher needs about one posting (from jobs + latest enrichment)."""

    title: str
    job_kind: str
    topic: str
    start_date: date | None
    start_asap: bool
    duration_months_min: int | None
    duration_months_max: int | None
    language: str | None
    remote: str | None
    locations: tuple[JobLocation, ...]
    skills_must: frozenset[str]
    skills_nice: frozenset[str]


@dataclass
class MatchResult:
    fits_wishes: bool
    wish_violations: list[str]
    notes: list[str]
    score: float
    rating: str  # strong | partial | weak
    matched: list[str] = field(default_factory=list)  # skills the candidate has
    learning: list[str] = field(default_factory=list)  # skills the candidate is learning
    missing_must: list[str] = field(default_factory=list)
    missing_nice: list[str] = field(default_factory=list)
    explanation: str = ""


# --- wishes -------------------------------------------------------------------------------


def _place_label(loc: JobLocation) -> str:
    if loc.city and loc.state:
        return f"{loc.city} ({loc.state})"
    return loc.city or loc.state or "Germany"


def check_wishes(job: JobFacts, profile: Profile) -> tuple[list[str], list[str]]:
    """Return (violations, notes)."""
    w = profile.wishes
    violations: list[str] = []
    notes: list[str] = []

    title = job.title.casefold()
    for word in w.exclude_title_words:
        if word.casefold() in title:
            violations.append(f"title contains '{word}'")

    if job.job_kind not in w.job_kinds:
        violations.append(f"kind is {job.job_kind}, you want {', '.join(w.job_kinds)}")
    if w.topics and job.topic not in w.topics:
        violations.append(f"topic is {job.topic}, you want {', '.join(w.topics)}")

    if job.start_date is not None:
        if w.start_from and job.start_date < w.start_from:
            violations.append(f"starts {job.start_date}, before your earliest start {w.start_from}")
        if w.start_until and job.start_date > w.start_until:
            violations.append(f"starts {job.start_date}, after your latest start {w.start_until}")
    elif job.start_asap:
        notes.append("start 'as soon as possible': ask whether your start date works")
    else:
        notes.append("start date not stated")

    lo = job.duration_months_min or job.duration_months_max
    hi = job.duration_months_max or job.duration_months_min
    if lo is not None and hi is not None:
        if w.duration_months_max and lo > w.duration_months_max:
            violations.append(
                f"lasts at least {lo} months, you want at most {w.duration_months_max}"
            )
        if w.duration_months_min and hi < w.duration_months_min:
            violations.append(
                f"lasts at most {hi} months, you want at least {w.duration_months_min}"
            )

    if job.language and job.language not in w.languages:
        violations.append(f"posting language is {job.language}")

    if not profile.places.anywhere:
        if job.remote == "remote" and w.remote_ok:
            notes.append("remote position")
        else:
            german = [loc for loc in job.locations if loc.country == "DE"]
            known = [loc for loc in german if loc.city or loc.state]
            fits = any(
                loc.city in profile.places.cities or loc.state in profile.places.states
                for loc in known
            )
            if not known:
                notes.append("exact location not stated")
            elif not fits:
                places = ", ".join(sorted({_place_label(loc) for loc in known}))
                violations.append(f"location {places} is not in your wished places")
    return violations, notes


# --- skills -------------------------------------------------------------------------------


@dataclass
class _Coverage:
    points: float = 0.0
    units: int = 0
    matched: list[str] = field(default_factory=list)
    learning: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    @property
    def ratio(self) -> float | None:
        return self.points / self.units if self.units else None


def _cover(skills: frozenset[str], categories: dict[str, str], profile: Profile) -> _Coverage:
    cov = _Coverage()
    fields = sorted(s for s in skills if categories.get(s) == FIELD_OF_STUDY)
    if fields:  # alternatives: one unit, satisfied by any of them
        cov.units += 1
        have = [f for f in fields if f in profile.have]
        if have:
            cov.points += 1
            cov.matched.extend(have)
        else:
            cov.missing.append("field of study: " + " / ".join(fields))
    for skill in sorted(skills - set(fields)):
        cov.units += 1
        if skill in profile.have:
            cov.points += 1
            cov.matched.append(skill)
        elif skill in profile.learning:
            cov.points += 0.5
            cov.learning.append(skill)
        else:
            cov.missing.append(skill)
    return cov


def _rating(score: float) -> str:
    if score >= STRONG_FROM:
        return "strong"
    return "partial" if score >= PARTIAL_FROM else "weak"


def _describe(label: str, cov: _Coverage) -> str:
    parts = [f"{label}: {cov.points:g} of {cov.units}"]
    if cov.matched:
        parts.append("you have " + ", ".join(cov.matched))
    if cov.learning:
        parts.append("learning " + ", ".join(cov.learning))
    if cov.missing:
        parts.append("missing " + ", ".join(cov.missing))
    return parts[0] + (" (" + "; ".join(parts[1:]) + ")" if len(parts) > 1 else "")


def match(job: JobFacts, profile: Profile, categories: dict[str, str]) -> MatchResult:
    violations, notes = check_wishes(job, profile)
    languages = {
        s for s in job.skills_must | job.skills_nice if categories.get(s) == SPOKEN_LANGUAGE
    }
    lacking = sorted(s for s in job.skills_must & languages if s not in profile.have)
    if lacking:
        violations.append("requires " + ", ".join(lacking))
    must = _cover(job.skills_must - languages, categories, profile)
    nice = _cover(job.skills_nice - job.skills_must - languages, categories, profile)

    if must.ratio is None and nice.ratio is None:
        score = 0.5
        notes.append("no specific skills found in the posting; rating is neutral")
    elif must.ratio is None:
        score = nice.ratio or 0.0
    elif nice.ratio is None:
        score = must.ratio
    else:
        score = MUST_WEIGHT * must.ratio + (1 - MUST_WEIGHT) * nice.ratio
    score = round(score, 4)
    rating = _rating(score)

    sentences = [f"Skill fit {rating} ({score:.0%})."]
    if must.units:
        sentences.append(_describe("Required", must) + ".")
    if nice.units:
        sentences.append(_describe("Optional", nice) + ".")
    if violations:
        sentences.append("Does not fit your wishes: " + "; ".join(violations) + ".")
    else:
        sentences.append("Fits your wishes.")
    if notes:
        sentences.append("Note: " + "; ".join(notes) + ".")

    return MatchResult(
        fits_wishes=not violations,
        wish_violations=violations,
        notes=notes,
        score=score,
        rating=rating,
        matched=must.matched + [s for s in nice.matched if s not in must.matched],
        learning=must.learning + [s for s in nice.learning if s not in must.learning],
        missing_must=must.missing,
        missing_nice=nice.missing,
        explanation=" ".join(sentences),
    )
