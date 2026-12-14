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
