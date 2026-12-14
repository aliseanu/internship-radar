import pytest

from radar.filters import is_relevant_title


@pytest.mark.parametrize(
    "title",
    [
        "Praktikant*in - Data Science / Analytics / GenAI (w/m/d)",
        "Pflichtpraktikum Software Engineering",
        "Werkstudent*in Data Engineering",
        "Working Student - Cloud",
        "Summer 2027 Intern - Software Engineer",
        "Internship- Sales or Solution Engineering Paths",
        "Masterarbeit: LLM-Evaluation",
        "Master Thesis - Computer Vision",
        "Praktikum Product Manager (m/w/d)",
        "Intern - Lead Generation",
        "Graduate Program Data & AI",
        "Trainee IT-Consulting",
    ],
)
def test_relevant_titles(title: str) -> None:
    assert is_relevant_title(title)


@pytest.mark.parametrize(
    "title",
    [
        "Internal Communications Specialist",  # "intern" must not match "internal"
        "International Sales Manager",
        "Manager HR IT Systems",
        "Senior Manager, Graduate Recruiting",  # seniority wins over the keyword
        "Director, University Programs Intern Hiring",
        "Account Executive - Public Sector Germany",
        "Sr. Data Engineer",
    ],
)
def test_irrelevant_titles(title: str) -> None:
    assert not is_relevant_title(title)


@pytest.mark.parametrize(
    "title",
    [
        "Gruppenpraktikum BWL (f/m/div) - Februar 2027",
        "Schülerpraktikum IT",
        "Praktikant Arbeitssicherheit (m/w/d)",
        "Werkstudent - Chemical Engineering in Power Electronics",
    ],
)
def test_titles_outside_the_project_focus_are_dropped(title: str) -> None:
    assert not is_relevant_title(title)


def test_focus_exclusions_can_be_passed_explicitly() -> None:
    assert is_relevant_title("Praktikant Arbeitssicherheit", focus_exclusions=())
    assert not is_relevant_title("Praktikum Data", focus_exclusions=("data",))
