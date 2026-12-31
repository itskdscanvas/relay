"""Where accepted events go. The one place a second implementation is expected."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from relay.modules.telemetry.repository import NewEvent, TelemetryRepository


@dataclass(frozen=True, slots=True)
class StoreResult:
    accepted: int
    duplicates: int


class EventSink(Protocol):
    async def store(self, owner_id: UUID, events: Sequence[NewEvent]) -> StoreResult:
        """Return only once the events would survive a crash.

        A queue can't know about duplicates at this point. Replacing Postgres here means
        changing what the API promises about them. See docs/adr/0003.
        """
        ...


class PostgresEventSink:
    def __init__(self, repository: TelemetryRepository) -> None:
        self._repository = repository

    async def store(self, owner_id: UUID, events: Sequence[NewEvent]) -> StoreResult:
        accepted = await self._repository.add_events(owner_id, events)
        await self._repository.commit()
        return StoreResult(accepted=accepted, duplicates=len(events) - accepted)
