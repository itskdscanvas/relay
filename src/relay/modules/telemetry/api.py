from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import AwareDatetime

from relay.core.errors import Unauthenticated
from relay.core.problems import PROBLEM_RESPONSES
from relay.modules.identity.public import CurrentSession, Identity, current_session
from relay.modules.telemetry.public import Telemetry
from relay.modules.telemetry.repository import NewEvent
from relay.modules.telemetry.schemas import (
    CreatedKeyOut,
    EventBatch,
    EventPageOut,
    IngestResult,
    KeyOut,
    KeyRequest,
    SummaryOut,
)

router = APIRouter(prefix="/api/v1/telemetry", tags=["telemetry"], responses=PROBLEM_RESPONSES)


async def _ingest_owner(request: Request, telemetry: Telemetry, identity: Identity) -> UUID:
    """Accept an ingest key or a session.

    A key that doesn't work is an error, even when the browser also sent a session cookie.
    Falling back to the session would hide the broken key from whoever has to fix it.
    """
    authorization = request.headers.get("authorization")
    if authorization is None:
        return (await current_session(request, identity)).user.id
    scheme, _, key = authorization.partition(" ")
    owner_id = await telemetry.find_key_owner(key.strip()) if scheme.lower() == "bearer" else None
    if owner_id is None:
        raise Unauthenticated("The ingest key is invalid or revoked.")
    return owner_id


@router.post("/events", status_code=202)
async def ingest_events(
    batch: EventBatch, telemetry: Telemetry, owner_id: Annotated[UUID, Depends(_ingest_owner)]
) -> IngestResult:
    """Store 1 to 100 events. Needs an ingest key as a bearer token, or a session."""
    events = [
        NewEvent(
            event_id=event.event_id,
            name=event.name,
            source=event.source,
            schema_version=event.schema_version,
            occurred_at=event.occurred_at,
            properties=event.properties,
        )
        for event in batch.events
    ]
    result = await telemetry.ingest(owner_id, events)
    return IngestResult(accepted=result.accepted, duplicates=result.duplicates)


@router.get("/events")
async def list_events(
    session: CurrentSession,
    telemetry: Telemetry,
    name: Annotated[str | None, Query(max_length=100, pattern=r"^[^\x00]*$")] = None,
    start: Annotated[AwareDatetime | None, Query(description="Inclusive")] = None,
    end: Annotated[AwareDatetime | None, Query(description="Exclusive")] = None,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> EventPageOut:
    """Your events, newest first. Pass `next_cursor` back as `cursor` for the next page."""
    page = await telemetry.list_events(
        session.user.id, name=name, start=start, end=end, cursor=cursor, limit=limit
    )
    return EventPageOut.model_validate(page)


@router.get("/summary")
async def summarise_events(
    session: CurrentSession,
    telemetry: Telemetry,
    bucket: Literal["hour", "day"] = "hour",
    start: Annotated[AwareDatetime | None, Query(description="Inclusive")] = None,
    end: Annotated[AwareDatetime | None, Query(description="Exclusive")] = None,
) -> SummaryOut:
    """Counts by name and UTC hour or day. Covers the last 24 hours unless told otherwise."""
    summary = await telemetry.summarise(session.user.id, bucket=bucket, start=start, end=end)
    return SummaryOut.model_validate(summary)


@router.post("/keys", status_code=201)
async def create_key(
    body: KeyRequest, session: CurrentSession, telemetry: Telemetry
) -> CreatedKeyOut:
    """Create an ingest key. The response is the only place the key ever appears."""
    created, key = await telemetry.create_key(session.user.id, body.name)
    return CreatedKeyOut(**KeyOut.model_validate(created).model_dump(), key=key)


@router.get("/keys")
async def list_keys(session: CurrentSession, telemetry: Telemetry) -> list[KeyOut]:
    return [KeyOut.model_validate(key) for key in await telemetry.list_keys(session.user.id)]


@router.delete("/keys/{key_id}", status_code=204)
async def revoke_key(key_id: UUID, session: CurrentSession, telemetry: Telemetry) -> None:
    await telemetry.revoke_key(session.user.id, key_id)
