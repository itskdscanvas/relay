from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from relay.modules.telemetry.models import EventRow, IngestKeyRow

type Bucket = Literal["hour", "day"]


@dataclass(frozen=True, slots=True)
class NewEvent:
    event_id: UUID
    name: str
    source: str
    schema_version: int
    occurred_at: datetime
    properties: dict[str, Any]


@dataclass(frozen=True, slots=True)
class SummaryRow:
    bucket: datetime
    name: str
    count: int


class TelemetryRepository:
    """Every read takes the owner, so no query can return somebody else's rows."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def commit(self) -> None:
        await self._session.commit()

    async def add_events(self, owner_id: UUID, events: Sequence[NewEvent]) -> int:
        """Insert events, skip the ones already stored, and return how many were new."""
        # A fixed order stops two overlapping batches from deadlocking on each other's rows.
        ordered = sorted(events, key=lambda event: event.event_id)
        statement = (
            insert(EventRow)
            .values([{"owner_id": owner_id, **asdict(event)} for event in ordered])
            .on_conflict_do_nothing(index_elements=[EventRow.owner_id, EventRow.event_id])
            .returning(EventRow.event_id)
        )
        return len((await self._session.scalars(statement)).all())

    async def list_events(
        self,
        owner_id: UUID,
        *,
        name: str | None,
        start: datetime | None,
        end: datetime | None,
        before: tuple[datetime, UUID] | None,
        limit: int,
    ) -> Sequence[EventRow]:
        """Newest first. `before` is the position of the last event already returned."""
        statement = select(EventRow).where(EventRow.owner_id == owner_id)
        if name is not None:
            statement = statement.where(EventRow.name == name)
        if start is not None:
            statement = statement.where(EventRow.occurred_at >= start)
        if end is not None:
            statement = statement.where(EventRow.occurred_at < end)
        if before is not None:
            statement = statement.where(
                tuple_(EventRow.occurred_at, EventRow.event_id) < tuple_(*before)
            )
        statement = statement.order_by(EventRow.occurred_at.desc(), EventRow.event_id.desc()).limit(
            limit
        )
        return (await self._session.scalars(statement)).all()

    async def summarise(
        self, owner_id: UUID, *, bucket: Bucket, start: datetime, end: datetime, limit: int
    ) -> list[SummaryRow]:
        period = func.date_trunc(bucket, EventRow.occurred_at, "UTC").label("period")
        statement = (
            select(period, EventRow.name, func.count())
            .where(
                EventRow.owner_id == owner_id,
                EventRow.occurred_at >= start,
                EventRow.occurred_at < end,
            )
            .group_by(period, EventRow.name)
            .order_by(period, EventRow.name)
            .limit(limit)
        )
        rows = await self._session.execute(statement)
        return [SummaryRow(*row) for row in rows]

    async def count_since(self, owner_id: UUID, start: datetime) -> int:
        statement = select(func.count()).where(
            EventRow.owner_id == owner_id, EventRow.occurred_at >= start
        )
        return await self._session.scalar(statement) or 0

    async def add_key(
        self, owner_id: UUID, name: str, prefix: str, key_hash: bytes
    ) -> IngestKeyRow:
        row = IngestKeyRow(owner_id=owner_id, name=name, prefix=prefix, key_hash=key_hash)
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return row

    async def list_keys(self, owner_id: UUID) -> Sequence[IngestKeyRow]:
        statement = (
            select(IngestKeyRow)
            .where(IngestKeyRow.owner_id == owner_id)
            .order_by(IngestKeyRow.created_at.desc(), IngestKeyRow.id.desc())
        )
        return (await self._session.scalars(statement)).all()

    async def revoke_key(self, owner_id: UUID, key_id: UUID, now: datetime) -> bool:
        """Revoke a key. Returns False if this owner has no such key."""
        statement = (
            update(IngestKeyRow)
            .where(IngestKeyRow.id == key_id, IngestKeyRow.owner_id == owner_id)
            .values(revoked_at=func.coalesce(IngestKeyRow.revoked_at, now))
            .returning(IngestKeyRow.id)
        )
        return await self._session.scalar(statement) is not None

    async def find_key_owner(self, key_hash: bytes) -> UUID | None:
        return await self._session.scalar(
            select(IngestKeyRow.owner_id).where(
                IngestKeyRow.key_hash == key_hash, IngestKeyRow.revoked_at.is_(None)
            )
        )
