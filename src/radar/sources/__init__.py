"""Source adapters, one per career-system type."""

from radar.config import CompanyConfig
from radar.http import PoliteClient
from radar.sources.base import SourceAdapter
from radar.sources.eightfold import EightfoldAdapter
from radar.sources.greenhouse import GreenhouseAdapter
from radar.sources.workday import WorkdayAdapter

ADAPTERS: dict[str, type[SourceAdapter]] = {
    adapter.source_type: adapter
    for adapter in (GreenhouseAdapter, EightfoldAdapter, WorkdayAdapter)
}


def adapter_for(company: CompanyConfig, client: PoliteClient) -> SourceAdapter:
    return ADAPTERS[company.source_type](company, client)


__all__ = ["ADAPTERS", "SourceAdapter", "adapter_for"]
