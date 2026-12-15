"""Application tracker: status rules, appointments and assigning mails to applications.

Pure functions without database access, so every rule can be tested in isolation. The rules are
taken over from the earlier version of the tracker:

* a status never moves backwards (an acknowledgement after an interview invitation changes
  nothing), except to `absage` or `zurueckgezogen`, which can end the process at any time;
* the same status again (e.g. a second interview date) only adds an event to the history;
* when it is unclear which application a mail belongs to, nothing is changed.
"""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, time
from typing import Literal, get_args

Status = Literal[
    "gefunden",
    "beworben",
    "eingangsbestaetigung",
    "in_pruefung",
    "rueckfrage",
    "interview_einladung",
    "zusage",
    "absage",
    "zurueckgezogen",
]
STATUSES: tuple[Status, ...] = get_args(Status)

#: What the mail classifier may answer (`sonstiges` = about an application, but no new status).
MailStatus = Literal[
    "eingangsbestaetigung", "interview_einladung", "absage", "zusage", "rueckfrage", "sonstiges"
]
MAIL_STATUSES: tuple[MailStatus, ...] = get_args(MailStatus)

FINAL: frozenset[Status] = frozenset({"absage", "zurueckgezogen"})
_RANK: dict[Status, int] = {
    "gefunden": 0,
    "beworben": 1,
    "eingangsbestaetigung": 2,
    "in_pruefung": 3,
    "rueckfrage": 3,
    "interview_einladung": 4,
    "zusage": 5,
}

#: Status names of the earlier tracker.
ARTIFACT_STATUS: dict[str, Status] = {
    "Geplant": "gefunden",
    "Beworben": "beworben",
    "Bestätigt": "eingangsbestaetigung",
    "In Prüfung": "in_pruefung",
    "Interview": "interview_einladung",
    "Angebot": "zusage",
    "Absage": "absage",
    "Zurückgezogen": "zurueckgezogen",
}


def next_status(current: Status, new: Status) -> Status | None:
    """The status to switch to, or None if `new` only adds an event to the history."""
    if current in FINAL or new == current:
        return None
    if new in FINAL:
        return new
    return new if _RANK[new] > _RANK[current] else None


def mail_status(value: MailStatus) -> Status | None:
    return None if value == "sonstiges" else value


# ---------------------------------------------------------------------------------------------
# Appointments
# ---------------------------------------------------------------------------------------------

_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{1,2}):(\d{2}))?")
_GERMAN = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})(?:\D{0,8}?(\d{1,2})[:.](\d{2}))?")


@dataclass(frozen=True)
class Appointment:
    day: date
    at: time | None = None


def parse_appointment(text: str) -> Appointment | None:
    """Read "2027-01-20T14:00", "2027-01-20" or "20.01.2027 um 14:00 Uhr"; else None."""
    text = text.strip()
    if not text:
        return None
    if m := _ISO.match(text):
        y, mo, d, h, mi = m.groups()
    elif m := _GERMAN.search(text):
        d, mo, y, h, mi = m.groups()
    else:
        return None
    try:
        day = date(int(y), int(mo), int(d))
        at = time(int(h), int(mi)) if h is not None and mi is not None else None
    except ValueError:
        return None
    return Appointment(day, at)


def keep_appointment(
    current: Appointment | None, new: Appointment | None, today: date
) -> Appointment | None:
    """The next appointment to show: a new one wins if it is not in the past and not earlier
    than a current one that is still ahead."""
    if new is None or new.day < today:
        return current
    if current is None or current.day < today or new.day >= current.day:
        return new
    return current


# ---------------------------------------------------------------------------------------------
# Assigning a mail to an application
# ---------------------------------------------------------------------------------------------

_LEGAL_WORDS = frozenset(
    {
        *("gmbh", "mbh", "ag", "se", "kg", "kgaa", "co", "ohg", "ug", "inc", "ltd", "llc", "plc"),
        *("corp", "corporation", "company", "group", "holding", "international"),
        *("deutschland", "germany", "the", "und", "and"),
    }
)
#: Applicant tracking systems: their domain says nothing about the company.
ATS_DOMAINS = frozenset(
    {
        "myworkday.com",
        "workday.com",
        "successfactors.com",
        "successfactors.eu",
        "sapsf.com",
        "sapsf.eu",
        "personio.de",
        "personio.com",
        "greenhouse.io",
        "greenhouse-mail.io",
        "lever.co",
        "hire.lever.co",
        "smartrecruiters.com",
        "softgarden.io",
        "softgarden.de",
        "dvinci.de",
        "dvinci-easy.com",
        "eightfold.ai",
        "icims.com",
        "taleo.net",
        "jobs.net",
        "recruitee.com",
        "join.com",
        "teamtailor.com",
        "rexx-systems.com",
        "onlyfy.io",
        "stepstone.de",
        "indeed.com",
        "linkedin.com",
    }
)


def _fold(text: str) -> str:
    text = text.lower().replace("ß", "ss")
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c))


def company_tokens(name: str) -> tuple[str, ...]:
    """ "Deutsche Telekom AG" -> ("deutsche", "telekom"); legal forms and filler words dropped."""
    words = re.split(r"[^a-z0-9]+", _fold(name))
    return tuple(w for w in words if w and w not in _LEGAL_WORDS)


def domain_label(domain: str) -> str:
    """ "de.kranich.com" -> "kranich", "mail.telekom.de" -> "telekom"."""
    parts = [p for p in domain.lower().split(".") if p]
    if len(parts) >= 3 and parts[-2] in {"co", "com", "org", "ac"}:
        return parts[-3]
    return parts[-2] if len(parts) >= 2 else (parts[0] if parts else "")


def is_ats(domain: str) -> bool:
    domain = domain.lower()
    return any(domain == d or domain.endswith("." + d) for d in ATS_DOMAINS)


def _contains(haystack: tuple[str, ...], needle: tuple[str, ...]) -> bool:
    n = len(needle)
    return n > 0 and any(haystack[i : i + n] == needle for i in range(len(haystack) - n + 1))


def same_company(a: str, b: str) -> bool:
    """Fuzzy, but strict enough: the shorter name must appear as a whole in the longer one.

    "Kranich" ~ "Kranich Deutschland GmbH", "Telekom" ~ "Deutsche Telekom AG", but
    "Deutsche Bank" !~ "Deutsche Telekom" (one shared word is not enough).
    """
    ta, tb = company_tokens(a), company_tokens(b)
    if not ta or not tb:
        return False
    short, long = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return _contains(long, short)


@dataclass(frozen=True)
class AppRef:
    """The parts of an application needed to assign a mail to it."""

    id: int
    company_name: str
    title: str
    sender_domain: str
    status: Status


def _title_overlap(a: str, b: str) -> int:
    ignore = {"m", "w", "d", "f", "div", "x", "mwd", "wmd"}
    wa = {w for w in re.split(r"[^a-z0-9]+", _fold(a)) if len(w) > 1 and w not in ignore}
    wb = {w for w in re.split(r"[^a-z0-9]+", _fold(b)) if len(w) > 1 and w not in ignore}
    return len(wa & wb)


def same_company_applications(
    applications: list[AppRef], *, company: str, sender: str
) -> list[AppRef]:
    """All applications at the company a mail is from (by company name or sender domain)."""
    local, _, domain = sender.lower().rpartition("@")
    hints = [company] if company else []
    if domain and not is_ats(domain):
        hints.append(domain_label(domain))
    elif local:
        hints.append(re.split(r"[^a-z0-9]", local)[0])
    return [
        app
        for app in applications
        if (domain and not is_ats(domain) and app.sender_domain == domain)
        or any(same_company(h, app.company_name) for h in hints if h)
    ]


def assign(
    applications: list[AppRef], *, company: str, sender: str, job_title: str = ""
) -> AppRef | None:
    """The application a mail belongs to, or None when there is none or it is ambiguous.

    `sender` is the full sender address. It is only used here, in memory, and never stored: for
    mails sent by an applicant tracking system (e.g. kranich@myworkday.com) the local part names the
    company.
    """
    found = same_company_applications(applications, company=company, sender=sender)
    if len(found) <= 1:
        return found[0] if found else None
    # Several applications at the same company: the job title decides, otherwise unclear.
    scored = sorted(found, key=lambda a: _title_overlap(job_title, a.title), reverse=True)
    best, second = (_title_overlap(job_title, a.title) for a in scored[:2])
    return scored[0] if best > second else None


#: Mail statuses that create an application when none exists at that company yet: the mail
#: proves an application was sent. A rejection or an unclear mail ("sonstiges") does not.
CREATES_APPLICATION: frozenset[MailStatus] = frozenset(
    {"eingangsbestaetigung", "rueckfrage", "interview_einladung", "zusage"}
)


def may_create(
    applications: list[AppRef], *, company: str, sender: str, status: MailStatus
) -> bool:
    """True when an application mail should create a new application.

    Only when the model named the company, the mail moves an application forward, and there is
    no application at that company at all. Several applications at one company with an unclear
    match stay unassigned: then a new entry would most likely be a duplicate.
    """
    name = company.strip()
    if len(company_tokens(name)) == 0 or status not in CREATES_APPLICATION:
        return False
    return not same_company_applications(applications, company=name, sender=sender)
