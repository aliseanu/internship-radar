"""A mail as the tracker sees it."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class MailMessage:
    gmail_id: str
    thread_id: str
    received_at: datetime
    #: Full sender address: used in memory to assign the mail, only the domain is stored.
    sender: str
    subject: str
    body: str
    mass_mail: bool = False  # has a List-Unsubscribe header

    @property
    def sender_domain(self) -> str:
        return self.sender.rpartition("@")[2].lower()
