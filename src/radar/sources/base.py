"""Common interface of all source adapters."""

import logging
from abc import ABC, abstractmethod
from collections.abc import Iterator
from typing import ClassVar, TypeVar

from radar.config import CompanyConfig
from radar.http import PoliteClient
from radar.models import JobPosting

log = logging.getLogger(__name__)

T = TypeVar("T")


class SourceAdapter(ABC):
    """Fetches the relevant postings of one company from one career system.

    Contract for implementations:

    * Yield only postings that pass the title filter and are located in Germany.
    * Fetch details only for postings that passed the cheap checks (fewer requests).
    * Let errors propagate. The pipeline treats any exception as "this company's fetch is
      incomplete" and then does not mark any of its postings as closed.
    """

    source_type: ClassVar[str]

    def __init__(self, company: CompanyConfig, client: PoliteClient) -> None:
        self.company = company
        self.client = client

    def source_config(self, kind: type[T]) -> T:
        """The company's source config, checked to be of the type this adapter expects."""
        source = self.company.source
        if not isinstance(source, kind):
            raise TypeError(
                f"{self.company.slug}: expected {kind.__name__}, got {type(source).__name__}"
            )
        return source

    @abstractmethod
    def fetch(self) -> Iterator[JobPosting]:
        """Yield the company's current relevant postings."""

    def fetch_all(self) -> list[JobPosting]:
        """Collect all postings, de-duplicated by external ID (first occurrence wins)."""
        unique: dict[str, JobPosting] = {}
        for posting in self.fetch():
            unique.setdefault(posting.external_id, posting)
        log.info("%s: %d relevant postings", self.company.slug, len(unique))
        return list(unique.values())
