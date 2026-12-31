import base64
import binascii
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from relay.core.config import Settings
from relay.core.errors import FieldError, NotFound, ValidationFailed
from relay.core.ratelimit import RateLimit, RateLimiter
from relay.core.security import hash_token, new_token
from relay.modules.telemetry.repository import Bucket, NewEvent, SummaryRow, TelemetryRepository
from relay.modules.telemetry.sink import EventSink, StoreResult

KEY_MARKER = "ik_"
KEY_PREFIX_LENGTH = 11
MAX_KEY_NAME_LENGTH = 100

EARLIEST_EVENT = datetime(2000, 1, 1, tzinfo=UTC)
MAX_CLOCK_SKEW = timedelta(minutes=5)
MAX_PROPERTIES_DEPTH = 20

MAX_SUMMARY_RANGE: dict[Bucket, timedelta] = {
    "hour": timedelta(days=31),
    "day": timedelta(days=366),
}
MAX_SUMMARY_ROWS = 10_000


@dataclass(frozen=True, slots=True)
class StoredEvent:
    event_id: UUID
    name: str
    source: str
    schema_version: int
    occurred_at: datetime
    received_at: datetime
    properties: dict[str, Any] = field(repr=False)


@dataclass(frozen=True, slots=True)
class EventPage:
    events: list[StoredEvent]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class Summary:
    start: datetime
    end: datetime
    rows: list[SummaryRow]
    truncated: bool


@dataclass(frozen=True, slots=True)
class IngestKey:
    id: UUID
    name: str
    prefix: str
    created_at: datetime
    revoked_at: datetime | None


class TelemetryService:
    def __init__(
        self,
        repository: TelemetryRepository,
        sink: EventSink,
        limiter: RateLimiter,
        settings: Settings,
    ) -> None:
        self._repository = repository
        self._sink = sink
        self._limiter = limiter
        self._max_properties_bytes = settings.max_event_properties_bytes
        self._ingest_per_owner = RateLimit(
            "ingest-owner", settings.ingest_requests_per_owner_per_minute, 60
        )

    async def ingest(self, owner_id: UUID, events: Sequence[NewEvent]) -> StoreResult:
        """Store a batch. One bad event refuses the whole batch, so a retry is always safe."""
        await self._limiter.hit(self._ingest_per_owner, str(owner_id))
        latest = datetime.now(UTC) + MAX_CLOCK_SKEW
        errors = []
        for position, event in enumerate(events):
            if not EARLIEST_EVENT <= event.occurred_at <= latest:
                errors.append(
                    FieldError(
                        f"events.{position}.occurred_at",
                        "Must be after the year 2000 and at most 5 minutes in the future.",
                    )
                )
            if problem := self._check_properties(event.properties):
                errors.append(FieldError(f"events.{position}.properties", problem))
        if errors:
            raise ValidationFailed(*errors)
        return await self._sink.store(owner_id, events)

    async def list_events(
        self,
        owner_id: UUID,
        *,
        name: str | None,
        start: datetime | None,
        end: datetime | None,
        cursor: str | None,
        limit: int,
    ) -> EventPage:
        rows = await self._repository.list_events(
            owner_id,
            name=name,
            start=_utc(start, "start"),
            end=_utc(end, "end"),
            before=_decode_cursor(cursor) if cursor else None,
            limit=limit + 1,  # one extra tells us whether another page exists
        )
        events = [
            StoredEvent(
                event_id=row.event_id,
                name=row.name,
                source=row.source,
                schema_version=row.schema_version,
                occurred_at=row.occurred_at,
                received_at=row.received_at,
                properties=row.properties,
            )
            for row in rows[:limit]
        ]
        more = len(rows) > limit
        return EventPage(events, _encode_cursor(events[-1]) if more else None)

    async def summarise(
        self, owner_id: UUID, *, bucket: Bucket, start: datetime | None, end: datetime | None
    ) -> Summary:
        """Count events by name and UTC hour or day. Defaults to the last 24 hours."""
        until = _utc(end, "end") or datetime.now(UTC)
        since = _utc(start, "start")
        if since is None:
            since = max(until, EARLIEST_EVENT) - timedelta(hours=24)
        if since >= until:
            raise ValidationFailed(FieldError("start", "Must be earlier than end."))
        if until - since > MAX_SUMMARY_RANGE[bucket]:
            days = MAX_SUMMARY_RANGE[bucket].days
            raise ValidationFailed(
                FieldError("start", f"A summary by {bucket} can cover at most {days} days.")
            )
        rows = await self._repository.summarise(
            owner_id, bucket=bucket, start=since, end=until, limit=MAX_SUMMARY_ROWS + 1
        )
        return Summary(since, until, rows[:MAX_SUMMARY_ROWS], len(rows) > MAX_SUMMARY_ROWS)

    async def count_last_day(self, owner_id: UUID) -> int:
        return await self._repository.count_since(owner_id, datetime.now(UTC) - timedelta(hours=24))

    async def create_key(self, owner_id: UUID, name: str) -> tuple[IngestKey, str]:
        """Create a key. The second value is the key itself, which is never available again."""
        label = name.strip()
        if not label or len(label) > MAX_KEY_NAME_LENGTH or not label.isprintable():
            raise ValidationFailed(
                FieldError("name", f"Use 1 to {MAX_KEY_NAME_LENGTH} printable characters.")
            )
        key = KEY_MARKER + new_token()
        row = await self._repository.add_key(
            owner_id, label, key[:KEY_PREFIX_LENGTH], hash_token(key)
        )
        created = IngestKey(row.id, row.name, row.prefix, row.created_at, row.revoked_at)
        await self._repository.commit()
        return created, key

    async def list_keys(self, owner_id: UUID) -> list[IngestKey]:
        rows = await self._repository.list_keys(owner_id)
        return [IngestKey(r.id, r.name, r.prefix, r.created_at, r.revoked_at) for r in rows]

    async def revoke_key(self, owner_id: UUID, key_id: UUID) -> None:
        if not await self._repository.revoke_key(owner_id, key_id, datetime.now(UTC)):
            raise NotFound("You have no ingest key with this ID.")
        await self._repository.commit()

    async def find_key_owner(self, key: str) -> UUID | None:
        """Return the owner of a key, unless it is unknown or revoked."""
        return await self._repository.find_key_owner(hash_token(key))

    def _check_properties(self, properties: dict[str, Any]) -> str | None:
        """Refuse what Postgres could not store, before it fails the whole batch."""
        if not _storable(properties, MAX_PROPERTIES_DEPTH):
            return f"Must not contain NUL characters or nest deeper than {MAX_PROPERTIES_DEPTH}."
        try:
            encoded = json.dumps(
                properties, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ).encode()
        except ValueError:  # NaN, Infinity or broken Unicode
            return "Must be valid JSON."
        if len(encoded) > self._max_properties_bytes:
            return f"Must be at most {self._max_properties_bytes} bytes of JSON."
        return None


def _storable(value: object, depth: int) -> bool:
    if isinstance(value, str):
        return "\x00" not in value
    if isinstance(value, dict):
        return depth > 0 and all(
            "\x00" not in key and _storable(item, depth - 1) for key, item in value.items()
        )
    if isinstance(value, list):
        return depth > 0 and all(_storable(item, depth - 1) for item in value)
    return True


def _utc(moment: datetime | None, name: str) -> datetime | None:
    if moment is None:
        return None
    try:
        return moment.astimezone(UTC)
    except OverflowError:
        raise ValidationFailed(FieldError(name, "Is out of range.")) from None


def _encode_cursor(event: StoredEvent) -> str:
    position = f"{event.occurred_at.astimezone(UTC).isoformat()}|{event.event_id}"
    return base64.urlsafe_b64encode(position.encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        moment, _, event_id = (
            base64.b64decode(cursor, altchars=b"-_", validate=True).decode().partition("|")
        )
        occurred_at = datetime.fromisoformat(moment)
        if occurred_at.utcoffset() != timedelta(0):
            raise ValueError("not UTC")
        return occurred_at, UUID(event_id)
    except ValueError, binascii.Error:
        raise ValidationFailed(FieldError("cursor", "Is not a cursor from this API.")) from None
