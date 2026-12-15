"""Status, appointment and assignment rules of the application tracker (no database)."""

from datetime import date, time

import pytest

from radar.applications import (
    Appointment,
    AppRef,
    assign,
    company_tokens,
    domain_label,
    keep_appointment,
    may_create,
    next_status,
    parse_appointment,
    same_company,
)


@pytest.mark.parametrize(
    ("current", "new", "expected"),
    [
        ("beworben", "eingangsbestaetigung", "eingangsbestaetigung"),
        ("eingangsbestaetigung", "interview_einladung", "interview_einladung"),
        ("interview_einladung", "eingangsbestaetigung", None),  # never backwards
        ("interview_einladung", "interview_einladung", None),  # second date: event only
        ("interview_einladung", "absage", "absage"),  # can always end
        ("gefunden", "zurueckgezogen", "zurueckgezogen"),
        ("absage", "interview_einladung", None),  # final stays final
        ("interview_einladung", "rueckfrage", None),
        ("eingangsbestaetigung", "rueckfrage", "rueckfrage"),
    ],
)
def test_next_status(current: str, new: str, expected: str | None) -> None:
    assert next_status(current, new) == expected  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2027-01-20T14:00", Appointment(date(2027, 1, 20), time(14, 0))),
        ("2027-01-20", Appointment(date(2027, 1, 20))),
        ("20.01.2027 um 14:00 Uhr", Appointment(date(2027, 1, 20), time(14, 0))),
        ("Mittwoch, 3.2.2027", Appointment(date(2027, 2, 3))),
        ("", None),
        ("nächste Woche", None),
        ("2027-02-30", None),
    ],
)
def test_parse_appointment(text: str, expected: Appointment | None) -> None:
    assert parse_appointment(text) == expected


def test_keep_appointment() -> None:
    today = date(2027, 1, 10)
    jan20, jan25 = Appointment(date(2027, 1, 20)), Appointment(date(2027, 1, 25))
    assert keep_appointment(None, jan20, today) == jan20
    assert keep_appointment(jan20, jan25, today) == jan25  # later appointment wins
    assert keep_appointment(jan25, jan20, today) == jan25  # not an earlier one ...
    past = Appointment(date(2027, 1, 5))
    assert keep_appointment(past, jan20, today) == jan20  # ... unless the current one is over
    assert keep_appointment(jan20, past, today) == jan20  # past appointments are ignored


def test_company_names() -> None:
    assert company_tokens("Kranich Deutschland GmbH") == ("kranich",)
    assert company_tokens("Müller & Söhne AG") == ("muller", "sohne")
    assert same_company("Telekom", "Deutsche Telekom AG")
    assert not same_company("Deutsche Bank", "Deutsche Telekom")
    assert (
        domain_label("de.kranich.com") == "kranich" and domain_label("example.co.uk") == "example"
    )


APPS = [
    AppRef(1, "Kranich", "Werkstudent Prozessberatung", "kranich.com", "beworben"),
    AppRef(2, "Deutsche Telekom AG", "Praktikum Data Analytics", "", "beworben"),
    AppRef(3, "Deutsche Telekom AG", "Werkstudent Softwareentwicklung", "", "beworben"),
]


def test_assign_by_domain_and_name() -> None:
    assert assign(APPS, company="", sender="karriere@de.kranich.com") == APPS[0]  # subdomain
    assert assign(APPS, company="", sender="info@example.org") is None
    assert assign(APPS, company="", sender="de_karriere@kranich.com") == APPS[0]
    assert assign(APPS, company="Kranich Deutschland", sender="x@unknown.org") == APPS[0]


def test_assign_uses_the_ats_local_part() -> None:
    assert assign(APPS, company="", sender="kranich@myworkday.com") == APPS[0]
    assert assign(APPS, company="", sender="noreply@myworkday.com") is None


def test_several_applications_at_one_company() -> None:
    mail = {"company": "Telekom", "sender": "jobs@telekom.de"}
    assert assign(APPS, **mail, job_title="Praktikant Data Analytics (m/w/d)") == APPS[1]
    assert assign(APPS, **mail, job_title="") is None  # unclear: change nothing


def test_may_create_only_for_a_new_company_and_a_forward_step() -> None:
    new = {"sender": "jobs@neu-firma.de", "status": "eingangsbestaetigung"}
    assert may_create(APPS, company="Neu Firma GmbH", **new)  # type: ignore[arg-type]
    assert not may_create(APPS, company="", **new)  # type: ignore[arg-type]  # no company named
    assert not may_create(APPS, company="GmbH", **new)  # type: ignore[arg-type]  # legal form only
    assert not may_create(
        APPS, company="Neu Firma GmbH", sender="jobs@neu-firma.de", status="absage"
    )
    assert not may_create(
        APPS, company="Neu Firma GmbH", sender="jobs@neu-firma.de", status="sonstiges"
    )
    # A company with applications already (even an unclear one among several) is never doubled.
    assert not may_create(
        APPS, company="Telekom", sender="jobs@telekom.de", status="eingangsbestaetigung"
    )
    assert not may_create(
        APPS, company="Irgendwas", sender="karriere@de.kranich.com", status="eingangsbestaetigung"
    )
