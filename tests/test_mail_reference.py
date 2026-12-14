"""Reference test logic with synthetic mails and a fake classifier."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from radar.mail.classify import ClassifyResult, MailClassification
from radar.mail.message import MailMessage
from radar.mail.reference import (
    CheckedMail,
    ReferenceReport,
    ReferenceRow,
    company_query,
    format_round,
    load_reference,
    run_reference,
    write_report,
    write_template,
)

T0 = datetime(2027, 1, 1, tzinfo=UTC)


def test_template_and_loading(tmp_path: Path) -> None:
    path = tmp_path / "referenz.csv"
    write_template(path, [("Beispiel AG", "Praktikum Data")])
    with pytest.raises(ValueError, match="erwarteter_status"):
        load_reference(path)  # still empty
    path.write_text(
        "firma;stelle;erwarteter_status\nBeispiel AG;Praktikum Data;Absage\n;;\n", "utf-8"
    )
    assert load_reference(path) == [ReferenceRow("Beispiel AG", "Praktikum Data", "absage")]


def test_company_query() -> None:
    assert company_query("Beispiel AG") == '("Beispiel AG" OR from:beispiel)'


def msg(gmail_id: str, sender: str, day: int) -> MailMessage:
    return MailMessage(gmail_id, "t", T0 + timedelta(days=day), sender, f"Betreff {gmail_id}", "")


def answer(firma: str, status: str, application: bool = True) -> ClassifyResult:
    c = MailClassification(
        ist_bewerbungsmail=application, firma=firma, stelle="", status=status,  # type: ignore[arg-type]
        termin="", begruendung="weil",
    )  # fmt: skip
    return ClassifyResult(c, 10_000, 1)


ROWS = [
    ReferenceRow("Beispiel AG", "", "interview_einladung"),
    ReferenceRow("Demo Bank", "", "absage"),
]
MAILS = {
    "Beispiel AG": [msg("a1", "jobs@beispiel.de", 1), msg("a2", "jobs@beispiel.de", 5)],
    "Demo Bank": [msg("b1", "hr@demo-bank.de", 2), msg("x1", "news@other.de", 3)],
}
ANSWERS = {
    "a1": answer("Beispiel AG", "eingangsbestaetigung"),
    "a2": answer("Beispiel AG", "interview_einladung"),
    "b1": answer("Demo Bank", "eingangsbestaetigung"),  # the rejection was missed
    "x1": answer("Fremdfirma", "absage"),  # a foreign mail recognised as application mail
}


def run() -> ReferenceReport:
    def fetch(row: ReferenceRow) -> list[MailMessage]:
        return MAILS[row.company]

    def check(message: MailMessage) -> CheckedMail:
        return CheckedMail(message, result=ANSWERS[message.gmail_id])

    outcomes, mails = run_reference(ROWS, fetch, check)
    return ReferenceReport("fake", 1, 90, outcomes, mails, T0)


def test_replay_and_false_alarms() -> None:
    report = run()
    assert [(o.detected, o.ok) for o in report.outcomes] == [
        ("interview_einladung", True),
        ("eingangsbestaetigung", False),
    ]
    assert [m.message.gmail_id for m in report.false_alarms] == ["x1"]
    assert report.average_seconds == 10.0


def test_report_lists_deviations_and_keeps_earlier_rounds(tmp_path: Path) -> None:
    report = run()
    path = tmp_path / "bericht.md"
    write_report(path, format_round(report, 1, ""))
    write_report(path, format_round(report, 2, "Prompt geschärft"))
    text = path.read_text(encoding="utf-8")
    assert text.index("## Runde 2") < text.index("## Runde 1")
    assert "**Ergebnis: 1 von 2 richtig.**" in text
    assert "### Abweichung: Demo Bank" in text and "Betreff b1" in text
    assert "### Mögliche Fehlalarme" in text and "Prompt geschärft" in text
