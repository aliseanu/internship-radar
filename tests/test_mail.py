"""Cleaning, pre-filter and classification of mails (fake model, synthetic mails)."""

from datetime import UTC, datetime
from typing import Any

import pytest

from radar.llm import LLMError, LLMProvider, LLMStopError
from radar.mail.classify import SCHEMA, MailClassification, build_user_prompt, classify
from radar.mail.clean import clean_body
from radar.mail.message import MailMessage
from radar.mail.prefilter import load_rules, skip_reason
from radar.settings import get_settings


def mail(**kwargs: Any) -> MailMessage:
    values: dict[str, Any] = {
        "gmail_id": "m1",
        "thread_id": "t1",
        "received_at": datetime(2027, 1, 10, 9, 0, tzinfo=UTC),
        "sender": "recruiting@beispiel.de",
        "subject": "Ihre Bewerbung als Werkstudent Data",
        "body": "Hallo, vielen Dank für Ihre Bewerbung.",
    }
    return MailMessage(**(values | kwargs))


def test_clean_removes_history_signature_and_links() -> None:
    body = (
        "Hallo Max,\n\nwir laden Sie ein: https://track.example.com/abc?x=1\n\n\n\n"
        "Viele Grüße\n-- \nErika Muster\nTel. 0123\n"
        "Am 01.01.2027 um 10:00 schrieb Max <max@example.com>:\n> alte Mail"
    )
    assert clean_body(body, 1000) == "Hallo Max,\n\nwir laden Sie ein: [Link]\n\nViele Grüße"


def test_clean_keeps_a_reply_header_at_the_top_and_cuts_long_text() -> None:
    assert clean_body("On Mon, Jan 1, 2027 Max wrote:\nText", 1000).endswith("Text")
    long = clean_body("x" * 50, 10)
    assert long == "x" * 10 + "\n[gekürzt]"


RULES = load_rules(get_settings().config_dir / "mail.yaml")


@pytest.mark.parametrize(
    ("message", "skipped"),
    [
        (mail(), False),
        (mail(sender="jobalerts-noreply@linkedin.com", subject="Neue Stelle"), True),
        (mail(subject="10 neue Jobs für dich"), True),
        (mail(subject="Unser Newsletter", mass_mail=True), True),
        (mail(subject="Your application was sent to ACME", mass_mail=True), False),
        # Same sender domain for job alerts and confirmations: the subject decides.
        (mail(sender="karriere@jobalerts-de.example.com", subject="Neue Stellen"), True),
        (mail(sender="karriere@jobalerts-de.example.com", subject="Ihre Bewerbung"), False),
        (mail(subject="Jobalert: Bewerbung jetzt möglich"), True),
    ],
)
def test_prefilter(message: MailMessage, skipped: bool) -> None:
    assert (skip_reason(message, RULES) is not None) == skipped


def test_search_terms_are_configured() -> None:
    assert "Absage" in RULES.search_terms


class FakeModel(LLMProvider):
    def __init__(self, answers: list[Any]) -> None:
        super().__init__(timeout_seconds=1, min_interval_seconds=0)
        self.model_id = "fake"
        self.answers = answers
        self.prompts: list[str] = []

    def extract_json(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        self.prompts.append(user)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        assert schema is SCHEMA
        return dict(answer)

    def _complete(self, system: str, user: str, schema: dict[str, Any]) -> str:
        raise NotImplementedError


GOOD = {
    "ist_bewerbungsmail": True,
    "firma": " Beispiel  AG ",
    "stelle": "Werkstudent Data",
    "status": "interview_einladung",
    "termin": "20.01.2027 um 14:00 Uhr",
    "begruendung": "Einladung zum Videointerview.",
}


def test_classification_normalises_the_answer() -> None:
    result = MailClassification.model_validate(GOOD)
    assert result.firma == "Beispiel AG"
    assert result.termin == "2027-01-20T14:00"
    alert = MailClassification.model_validate(GOOD | {"ist_bewerbungsmail": False})
    assert (alert.status, alert.termin) == ("sonstiges", "")


def test_question_summary_only_for_a_query() -> None:
    asked = MailClassification.model_validate(
        GOOD | {"status": "rueckfrage", "frage": "  Bitte   Zeugnisse nachreichen "}
    )
    assert asked.frage == "Bitte Zeugnisse nachreichen"
    invite = MailClassification.model_validate(GOOD | {"frage": "Erfunden"})
    assert invite.frage == ""
    assert MailClassification.model_validate(GOOD).frage == ""  # answers without the field


def test_classify_retries_an_invalid_answer_once() -> None:
    model = FakeModel([LLMError("not JSON"), GOOD])
    result = classify(model, mail(), max_chars=12_000)
    assert result.attempts == 2 and result.classification is not None
    assert result.classification.status == "interview_einladung"


def test_classify_gives_up_after_the_second_invalid_answer() -> None:
    model = FakeModel([LLMError("not JSON"), {"status": "maybe"}])
    result = classify(model, mail(), max_chars=12_000)
    assert result.classification is None and result.error


def test_server_down_stops_the_run() -> None:
    with pytest.raises(LLMStopError):
        classify(FakeModel([LLMStopError("down")]), mail(), max_chars=12_000)


def test_prompt_contains_header_and_cleaned_body() -> None:
    prompt = build_user_prompt(mail(body="Text\n> zitiert"), 12_000)
    assert prompt.startswith("Von: recruiting@beispiel.de\nDatum: 2027-01-10\nBetreff: Ihre")
    assert "zitiert" not in prompt and "<mail>\nText\n</mail>" in prompt
