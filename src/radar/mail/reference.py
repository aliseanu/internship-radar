"""Reference test: does the tracker find the known status of real applications?

The user lists applications with a known status in `referenz/referenz.csv`. For every company the
mails of the last N days are searched, classified locally and replayed through the same status
rules the daily run uses. The report goes to `referenz/bericht.md`, which stays on this computer
(git-ignored). Nothing is written to the database and no mail is changed.
"""

import csv
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from radar.applications import (
    STATUSES,
    AppRef,
    Status,
    assign,
    company_tokens,
    mail_status,
    next_status,
)
from radar.mail.classify import ClassifyResult
from radar.mail.message import MailMessage

#: Statuses a mail can lead to, plus `beworben` (no answer yet).
EXPECTABLE: tuple[Status, ...] = tuple(s for s in STATUSES if s != "gefunden")


@dataclass(frozen=True)
class ReferenceRow:
    company: str
    title: str
    expected: Status


def load_reference(path: Path) -> list[ReferenceRow]:
    rows: list[ReferenceRow] = []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for n, row in enumerate(csv.DictReader(handle, delimiter=";"), start=2):
            company = (row.get("firma") or "").strip()
            expected = (row.get("erwarteter_status") or "").strip().lower()
            if not company:
                continue
            if expected not in EXPECTABLE:
                raise ValueError(
                    f"{path.name} line {n}: erwarteter_status {expected!r} must be one of "
                    + ", ".join(EXPECTABLE)
                )
            rows.append(ReferenceRow(company, (row.get("stelle") or "").strip(), expected))
    return rows


def write_template(path: Path, rows: Iterable[tuple[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(["firma", "stelle", "erwarteter_status"])
        for company, title in rows:
            writer.writerow([company, title, ""])


def company_query(company: str) -> str:
    """Gmail search part for one company: its name or a sender containing its main word."""
    tokens = company_tokens(company)
    sender = f" OR from:{tokens[0]}" if tokens else ""
    return f'("{company}"{sender})'


@dataclass
class CheckedMail:
    message: MailMessage
    skipped: str | None = None
    result: ClassifyResult | None = None
    row: int | None = None  # index of the reference row the mail was assigned to


@dataclass
class ReferenceOutcome:
    row: ReferenceRow
    detected: Status
    mails: list[CheckedMail] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.detected == self.row.expected

    def counts(self, index: int) -> tuple[int, int, int, int]:
        """Found, skipped by the pre-filter, judged by the model, assigned to this row."""
        skipped = sum(m.skipped is not None for m in self.mails)
        judged = sum(m.result is not None for m in self.mails)
        assigned = sum(m.row == index for m in self.mails)
        return len(self.mails), skipped, judged, assigned


def replay(row: ReferenceRow, mails: list[CheckedMail]) -> Status:
    """Apply the status rules to the classified mails of one application, oldest first."""
    status: Status = "beworben"
    for mail in sorted(mails, key=lambda m: m.message.received_at):
        c = mail.result.classification if mail.result else None
        if c is None or not c.ist_bewerbungsmail:
            continue
        new = mail_status(c.status)
        if new is not None:
            status = next_status(status, new) or status
    return status


def assign_mails(rows: list[ReferenceRow], mails: list[CheckedMail]) -> None:
    refs = [AppRef(i, r.company, r.title, "", "beworben") for i, r in enumerate(rows)]
    for mail in mails:
        mail.row = None
    for mail in mails:
        c = mail.result.classification if mail.result else None
        if c is None or not c.ist_bewerbungsmail:
            continue
        found = assign(refs, company=c.firma, sender=mail.message.sender, job_title=c.stelle)
        mail.row = found.id if found else None


@dataclass
class ReferenceReport:
    model: str
    prompt_version: int
    days: int
    outcomes: list[ReferenceOutcome]
    mails: list[CheckedMail]
    started_at: datetime

    @property
    def classified(self) -> list[CheckedMail]:
        return [m for m in self.mails if m.result is not None]

    @property
    def false_alarms(self) -> list[CheckedMail]:
        """Recognised as an application mail, but belongs to none of the listed applications.

        Can also be an application that is simply not in the reference list: check by hand.
        """
        return [
            m
            for m in self.classified
            if m.result
            and m.result.classification
            and m.result.classification.ist_bewerbungsmail
            and m.row is None
        ]

    @property
    def average_seconds(self) -> float:
        durations = [m.result.duration_ms for m in self.classified if m.result]
        return sum(durations) / len(durations) / 1000 if durations else 0.0


def _cell(text: str) -> str:
    return text.replace("|", "/").replace("\n", " ")


def _mail_line(m: CheckedMail) -> str:
    c = m.result.classification if m.result else None
    if m.skipped:
        verdict = f"übersprungen ({m.skipped})"
    elif c is None:
        verdict = f"Fehler: {m.result.error if m.result else '?'}"
    else:
        flag = "Bewerbungsmail" if c.ist_bewerbungsmail else "keine Bewerbungsmail"
        termin = f", Termin {c.termin}" if c.termin else ""
        verdict = f"{flag}, **{c.status}**{termin} - {c.begruendung}"
    return f"- {m.message.received_at:%Y-%m-%d} | {_cell(m.message.subject)} | {_cell(verdict)}"


def format_round(report: ReferenceReport, round_no: int, change: str) -> str:
    ok = sum(o.ok for o in report.outcomes)
    lines = [
        f"## Runde {round_no} - {report.started_at:%Y-%m-%d %H:%M}",
        "",
        f"Modell `{report.model}`, Prompt-Version {report.prompt_version}, "
        f"Zeitraum {report.days} Tage. Änderung gegenüber vorher: {change or '-'}",
        "",
        f"**Ergebnis: {ok} von {len(report.outcomes)} richtig.** "
        f"Geprüfte Mails: {len(report.mails)} (davon {len(report.classified)} vom Modell "
        f"bewertet, {len(report.mails) - len(report.classified)} vom Vorfilter übersprungen). "
        f"Mögliche Fehlalarme: {len(report.false_alarms)}. "
        f"Durchschnittliche Dauer pro Mail: {report.average_seconds:.1f} s.",
        "",
        "| Firma | Stelle | erwartet | erkannt | |",
        "|---|---|---|---|---|",
    ]
    for o in report.outcomes:
        mark = "ok" if o.ok else "**abweichend**"
        lines.append(
            f"| {_cell(o.row.company)} | {_cell(o.row.title)} | {o.row.expected} | "
            f"{o.detected} | {mark} |"
        )
    # Every row lists its mails: an "ok" without any classified mail is only luck.
    for index, o in enumerate(report.outcomes):
        head = "Abweichung" if not o.ok else "ok"
        lines += [
            "",
            f"### {head}: {o.row.company} - {o.row.title} "
            f"(erwartet {o.row.expected}, erkannt {o.detected})",
            "",
        ]
        lines += [_mail_line(m) + (" | zugeordnet" if m.row == index else "") for m in o.mails] or [
            "- keine passende Mail gefunden"
        ]
    if report.false_alarms:
        lines += [
            "",
            "### Mögliche Fehlalarme",
            "",
            "Als Bewerbungsmail erkannt, aber keiner Zeile aus referenz.csv zugeordnet. Bitte "
            "prüfen: fremde Mail (Fehlalarm) oder eine Bewerbung, die nicht in der Liste steht?",
            "",
        ]
        lines += [_mail_line(m) for m in report.false_alarms]
    return "\n".join(lines) + "\n"


def write_report(path: Path, section: str) -> None:
    """Newest round on top; earlier rounds stay in the file as the change log."""
    title = "# Referenztest Bewerbungs-Tracker\n\n"
    previous = path.read_text(encoding="utf-8").removeprefix(title) if path.exists() else ""
    path.write_text(title + section + ("\n---\n\n" + previous if previous else ""), "utf-8")


def run_reference(
    rows: list[ReferenceRow],
    fetch: Callable[[ReferenceRow], list[MailMessage]],
    check: Callable[[MailMessage], CheckedMail],
) -> tuple[list[ReferenceOutcome], list[CheckedMail]]:
    """Search, classify (each mail once, even if several companies find it) and replay."""
    seen: dict[str, CheckedMail] = {}
    per_row: list[list[str]] = []
    for row in rows:
        ids = []
        for message in fetch(row):
            if message.gmail_id not in seen:
                seen[message.gmail_id] = check(message)
            ids.append(message.gmail_id)
        per_row.append(ids)
    mails = list(seen.values())
    assign_mails(rows, mails)
    outcomes = []
    for index, (row, ids) in enumerate(zip(rows, per_row, strict=True)):
        own = [seen[i] for i in ids]
        assigned = [m for m in own if m.row == index]
        outcomes.append(ReferenceOutcome(row, replay(row, assigned), own))
    return outcomes, mails
