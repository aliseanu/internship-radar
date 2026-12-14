from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from radar.matching import JobFacts, JobLocation, match
from radar.profile import EXAMPLE_PROFILE, Profile, load_profile, resolve_places
from radar.skills import Taxonomy, load_taxonomy


@pytest.fixture(scope="module")
def taxonomy() -> Taxonomy:
    return load_taxonomy()


PROFILE_YAML = """
id: test
wishes:
  job_kinds: [internship, working_student]
  topics: [ai, data]
  start_from: 2027-02-01
  start_until: 2027-04-30
  duration_months_min: 3
  duration_months_max: 6
  locations: [Nordrhein-Westfalen, Berlin]
  remote_ok: true
  languages: [de, en]
  exclude_title_words: [sales]
skills:
  have: [Wirtschaftsinformatik, Python, SQL, Deutsch, English]
  learning: [Machine Learning]
"""


@pytest.fixture
def profile(tmp_path: Path, taxonomy: Taxonomy) -> Profile:
    path = tmp_path / "profile.yaml"
    path.write_text(PROFILE_YAML, encoding="utf-8")
    return load_profile(path, taxonomy)


KOELN = JobLocation("Köln", "Nordrhein-Westfalen", "DE")
MUENCHEN = JobLocation("München", "Bayern", "DE")


def job(**overrides: object) -> JobFacts:
    base = JobFacts(
        title="Praktikum Data Analytics",
        job_kind="internship",
        topic="data",
        start_date=date(2027, 3, 1),
        start_asap=False,
        duration_months_min=6,
        duration_months_max=6,
        language="de",
        remote="hybrid",
        locations=(KOELN,),
        skills_must=frozenset({"Python", "SQL", "Computer Science", "Business Informatics"}),
        skills_nice=frozenset({"Machine Learning", "Tableau"}),
    )
    return replace(base, **overrides)  # type: ignore[arg-type]


def test_profile_normalises_skills_and_places(profile: Profile) -> None:
    assert profile.have == {"Business Informatics", "Python", "SQL", "German", "English"}
    assert profile.learning == {"Machine Learning"}
    assert profile.places.states == {"Nordrhein-Westfalen"}
    assert profile.places.cities == {"Berlin"}  # Berlin is a city and a state; both match
    assert len(profile.version) == 16


def test_example_profile_is_valid(taxonomy: Taxonomy) -> None:
    profile = load_profile(EXAMPLE_PROFILE, taxonomy)
    assert profile.id == "demo"
    assert profile.warnings == ()


def test_unknown_place_is_rejected(taxonomy: Taxonomy) -> None:
    from radar.locations import default_gazetteer

    with pytest.raises(ValueError, match="Atlantis"):
        resolve_places(["Atlantis"], default_gazetteer())


def test_good_posting_is_strong_and_fits(profile: Profile, taxonomy: Taxonomy) -> None:
    result = match(job(), profile, taxonomy.categories)
    # must: field of study (one unit, satisfied by Business Informatics), Python, SQL -> 3/3
    # nice: Machine Learning (learning, 0.5), Tableau (0) -> 0.25
    assert result.score == pytest.approx(0.75 * 1 + 0.25 * 0.25)
    assert result.rating == "strong"
    assert result.fits_wishes
    assert result.learning == ["Machine Learning"]
    assert result.missing_nice == ["Tableau"]
    assert "Fits your wishes" in result.explanation


def test_missing_field_of_study_is_one_requirement(profile: Profile, taxonomy: Taxonomy) -> None:
    result = match(
        job(skills_must=frozenset({"Physics", "Mathematics", "Python"}), skills_nice=frozenset()),
        profile,
        taxonomy.categories,
    )
    assert result.missing_must == ["field of study: Mathematics / Physics"]
    assert result.score == pytest.approx(0.5)
    assert result.rating == "partial"


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"job_kind": "thesis"}, "kind is thesis"),
        ({"topic": "hardware"}, "topic is hardware"),
        ({"start_date": date(2026, 12, 1)}, "before your earliest start"),
        ({"start_date": date(2027, 9, 1)}, "after your latest start"),
        ({"duration_months_min": 12, "duration_months_max": 12}, "at least 12 months"),
        ({"locations": (MUENCHEN,)}, "München (Bayern)"),
        ({"title": "Werkstudent Sales Operations"}, "title contains 'sales'"),
        ({"language": "other"}, "posting language"),
    ],
)
def test_each_violated_wish_is_named(
    profile: Profile, taxonomy: Taxonomy, overrides: dict[str, object], expected: str
) -> None:
    result = match(job(**overrides), profile, taxonomy.categories)
    assert not result.fits_wishes
    assert any(expected in v for v in result.wish_violations), result.wish_violations


def test_unknown_values_are_never_violations(profile: Profile, taxonomy: Taxonomy) -> None:
    result = match(
        job(
            start_date=None,
            start_asap=True,
            duration_months_min=None,
            duration_months_max=None,
            locations=(JobLocation(None, None, "DE"),),
        ),
        profile,
        taxonomy.categories,
    )
    assert result.fits_wishes
    assert any("as soon as possible" in n for n in result.notes)
    assert any("location not stated" in n for n in result.notes)


def test_remote_posting_fits_any_place(profile: Profile, taxonomy: Taxonomy) -> None:
    result = match(job(remote="remote", locations=(MUENCHEN,)), profile, taxonomy.categories)
    assert result.fits_wishes


def test_no_skills_gives_neutral_rating(profile: Profile, taxonomy: Taxonomy) -> None:
    result = match(
        job(skills_must=frozenset(), skills_nice=frozenset()), profile, taxonomy.categories
    )
    assert (result.score, result.rating) == (0.5, "partial")


def test_duration_overlap(profile: Profile, taxonomy: Taxonomy) -> None:
    # 3-6 months wished; a 5-6 month posting overlaps, a 1-2 month posting does not.
    assert match(job(duration_months_min=5), profile, taxonomy.categories).fits_wishes
    short = match(job(duration_months_min=1, duration_months_max=2), profile, taxonomy.categories)
    assert not short.fits_wishes


def test_languages_do_not_inflate_the_score(profile: Profile, taxonomy: Taxonomy) -> None:
    result = match(
        job(skills_must=frozenset({"German", "English"}), skills_nice=frozenset()),
        profile,
        taxonomy.categories,
    )
    assert (result.score, result.rating) == (0.5, "partial")  # neutral, not 100 %
    assert result.fits_wishes


def test_missing_required_language_is_a_violated_wish(profile: Profile, taxonomy: Taxonomy) -> None:
    facts = job(skills_must=frozenset({"Python", "French"}), skills_nice=frozenset())
    result = match(facts, profile, taxonomy.categories)
    assert "requires French" in result.wish_violations
    assert result.score == 1.0
