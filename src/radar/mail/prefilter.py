"""Rule-based pre-filter: skip job alerts and newsletters before the (slow) model sees them."""

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict

from radar.mail.message import MailMessage


class MailRules(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    search_terms: tuple[str, ...]
    skip_sender_parts: tuple[str, ...] = ()
    skip_subject_parts: tuple[str, ...] = ()
    keep_subject_parts: tuple[str, ...] = ()


def load_rules(path: Path) -> MailRules:
    return MailRules.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def skip_reason(message: MailMessage, rules: MailRules) -> str | None:
    """Why the mail can be skipped without the model, or None if the model should look at it."""
    sender, subject = message.sender.lower(), message.subject.lower()
    for part in rules.skip_subject_parts:
        if part.lower() in subject:
            return f"subject matches '{part}'"
    # The sender alone is weak evidence: one company, for example, sends receipt confirmations and job
    # alerts from the same "jobalerts" domain. An application word in the subject wins.
    if any(word.lower() in subject for word in rules.keep_subject_parts):
        return None
    for part in rules.skip_sender_parts:
        if part.lower() in sender:
            return f"sender matches '{part}' and no application word in the subject"
    if message.mass_mail:
        return "mass mailing (List-Unsubscribe) without application words in the subject"
    return None
