"""Common data models shared by all source adapters and the pipeline."""

from datetime import date

from pydantic import BaseModel, ConfigDict, Field


class JobPosting(BaseModel):
    """One posting as returned by a source adapter, before it is stored.

    Every adapter converts its source-specific JSON into this shape, so the rest of the pipeline
    never needs to know which career system a posting came from.
    """

    model_config = ConfigDict(frozen=True)

    external_id: str = Field(min_length=1, description="ID of the posting in the source system.")
    title: str = Field(min_length=1)
    url: str = Field(min_length=1, description="Public link to the original posting.")
    locations: tuple[str, ...] = Field(
        default=(), description="Location strings exactly as the source provides them."
    )
    description_html: str = Field(default="", description="Description as HTML (may be empty).")
    posted_at: date | None = None
    deadline: date | None = Field(default=None, description="Deadline stated by the source.")
    employment_type_raw: str | None = None
