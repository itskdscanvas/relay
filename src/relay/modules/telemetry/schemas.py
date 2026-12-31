from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

# Letters, digits and separators only, so names stay readable in URLs, charts and logs.
Label = Annotated[
    str, Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:/\-]*$")
]


class EventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    name: Label
    occurred_at: AwareDatetime
    source: Label
    schema_version: int = Field(ge=1, le=32_767)
    properties: dict[str, Any] = {}


class EventBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[EventIn] = Field(min_length=1, max_length=100)


class IngestResult(BaseModel):
    accepted: int
    duplicates: int


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    event_id: UUID
    name: str
    occurred_at: datetime
    received_at: datetime
    source: str
    schema_version: int
    properties: dict[str, Any]


class EventPageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    events: list[EventOut]
    next_cursor: str | None


class SummaryRowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    bucket: datetime
    name: str
    count: int


class SummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    start: datetime
    end: datetime
    rows: list[SummaryRowOut]
    truncated: bool


class KeyRequest(BaseModel):
    name: str


class KeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    prefix: str
    created_at: datetime
    revoked_at: datetime | None


class CreatedKeyOut(KeyOut):
    key: str
    """Shown once. Only its hash is stored."""
