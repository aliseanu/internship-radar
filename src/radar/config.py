"""Load and validate `config/companies.yaml`.

Each company names a `source_type` and a source-specific `config`. Pydantic validates the config
against the model for that source type (a *discriminated union*), so a typo in the YAML file is
reported at start-up with a clear message instead of failing halfway through a run.
"""

from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

DEFAULT_QUERIES = ("intern", "praktikum", "werkstudent", "working student", "thesis")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GreenhouseConfig(_Strict):
    source_type: Literal["greenhouse"]
    board_token: str = Field(pattern=r"^[a-z0-9_-]+$")


class EightfoldConfig(_Strict):
    source_type: Literal["eightfold"]
    host: str = Field(description="Career-site host, e.g. jobs.vodafone.com")
    domain: str = Field(description="Eightfold tenant domain, e.g. vodafone.com")
    location: str = "Germany"
    queries: tuple[str, ...] = DEFAULT_QUERIES
    page_size: int = Field(default=10, ge=1, le=50)
    max_pages_per_query: int = Field(default=20, ge=1)


class WorkdayConfig(_Strict):
    source_type: Literal["workday"]
    tenant: str
    instance: str = Field(pattern=r"^wd\d+$", description="Workday data center, e.g. wd5")
    site: str
    queries: tuple[str, ...] = DEFAULT_QUERIES
    page_size: int = Field(default=20, ge=1, le=20)
    max_pages_per_query: int = Field(default=20, ge=1)

    @property
    def base_url(self) -> str:
        return f"https://{self.tenant}.{self.instance}.myworkdayjobs.com"


SourceConfig = Annotated[
    GreenhouseConfig | EightfoldConfig | WorkdayConfig, Field(discriminator="source_type")
]


class CompanyConfig(_Strict):
    slug: str = Field(pattern=r"^[a-z0-9-]+$")
    name: str
    active: bool = True
    excluded_reason: str | None = Field(
        default=None, description="Why an inactive company is not fetched (legal/technical)."
    )
    source: SourceConfig

    @property
    def source_type(self) -> str:
        return self.source.source_type

    @model_validator(mode="after")
    def _inactive_needs_reason(self) -> "CompanyConfig":
        if not self.active and not self.excluded_reason:
            raise ValueError(f"{self.slug}: inactive companies must state an excluded_reason")
        return self


class CompaniesFile(_Strict):
    companies: list[CompanyConfig]

    @model_validator(mode="after")
    def _unique_slugs(self) -> "CompaniesFile":
        slugs = [c.slug for c in self.companies]
        duplicates = {s for s in slugs if slugs.count(s) > 1}
        if duplicates:
            raise ValueError(f"duplicate company slugs: {sorted(duplicates)}")
        return self


def load_companies(path: Path) -> list[CompanyConfig]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return CompaniesFile.model_validate(data).companies
