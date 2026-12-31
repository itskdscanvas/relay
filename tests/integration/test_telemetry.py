import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import text

from relay.core.config import Settings
from relay.core.db import Database
from tests.conftest import BASE_URL
from tests.integration.conftest import Member

EVENTS = "/api/v1/telemetry/events"
SUMMARY = "/api/v1/telemetry/summary"
KEYS = "/api/v1/telemetry/keys"
NOW = datetime.now(UTC)


def event(**overrides: Any) -> dict[str, Any]:
    return {
        "event_id": str(uuid4()),
        "name": "page.viewed",
        "occurred_at": NOW.isoformat(),
        "source": "web",
        "schema_version": 1,
        "properties": {"path": "/pricing"},
    } | overrides


async def send(member: Member, *events: dict[str, Any]) -> Response:
    # json.dumps escapes broken Unicode, which the client's own encoder refuses to send.
    return await member.client.post(
        EVENTS,
        content=json.dumps({"events": events}),
        headers=member.csrf | {"content-type": "application/json"},
    )


async def listed(member: Member, **params: Any) -> list[str]:
    response = await member.client.get(EVENTS, params=params)
    assert response.status_code == 200, response.text
    return [item["event_id"] for item in response.json()["events"]]


async def create_key(member: Member, name: str = "server") -> dict[str, Any]:
    response = await member.client.post(KEYS, json={"name": name}, headers=member.csrf)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


@pytest.fixture
async def machine(app: FastAPI) -> Any:
    """A client without any cookies, like a server sending events."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE_URL) as client:
        yield client


class TestIngest:
    async def test_events_are_stored_before_the_202(self, app: FastAPI, ada: Member) -> None:
        response = await send(ada, event(), event())
        assert response.status_code == 202
        assert response.json() == {"accepted": 2, "duplicates": 0}
        database: Database = app.state.database
        async with database.session() as session:
            assert await session.scalar(text("SELECT count(*) FROM telemetry_events")) == 2

    async def test_duplicates_are_stored_once(self, ada: Member) -> None:
        first, second = event(), event()
        await send(ada, first)
        response = await send(ada, first, second, second)
        assert response.json() == {"accepted": 1, "duplicates": 2}
        assert len(await listed(ada)) == 2

    async def test_two_owners_can_use_the_same_event_id(self, ada: Member, grace: Member) -> None:
        shared = event()
        assert (await send(ada, shared)).json()["accepted"] == 1
        assert (await send(grace, shared)).json()["accepted"] == 1

    async def test_overlapping_batches_at_the_same_time(self, ada: Member) -> None:
        batch = [event() for _ in range(100)]
        results = await asyncio.gather(
            *(send(ada, *(batch if n % 2 else reversed(batch))) for n in range(8))
        )
        assert {r.status_code for r in results} == {202}
        assert sum(r.json()["accepted"] for r in results) == 100

    @pytest.mark.parametrize(("size", "status"), [(0, 422), (1, 202), (100, 202), (101, 422)])
    async def test_batch_size(self, ada: Member, size: int, status: int) -> None:
        assert (await send(ada, *(event() for _ in range(size)))).status_code == status

    async def test_a_full_batch_of_the_largest_events_fits(self, ada: Member) -> None:
        filler = {"p": "x" * (8192 - len('{"p":""}'))}
        response = await send(ada, *(event(properties=filler) for _ in range(100)))
        assert response.status_code == 202

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("event_id", "not-a-uuid"),
            ("name", ""),
            ("name", "has spaces"),
            ("name", "x" * 101),
            ("source", "a\x00b"),
            ("schema_version", 0),
            ("schema_version", 40_000),
            ("occurred_at", "2026-01-01T00:00:00"),
            ("occurred_at", "0001-01-01T00:00:00+14:00"),
            ("occurred_at", "9999-12-31T23:59:59-14:00"),
            ("properties", []),
            ("properties", {"a": "x" * 8192}),
            ("properties", {"a": "nul\x00"}),
            ("properties", {"nul\x00": 1}),
            ("properties", {"a": "\ud800"}),
            ("properties", {"\ud800": 1}),
        ],
    )
    async def test_bad_events_refuse_the_batch(
        self, ada: Member, field: str, value: object
    ) -> None:
        response = await send(ada, event(), event(**{field: value}))
        assert response.status_code == 422, response.text
        assert response.json()["errors"][0]["field"].startswith(f"events.1.{field}")
        assert await listed(ada) == []

    async def test_clocks_may_run_a_little_fast(self, ada: Member) -> None:
        now = datetime.now(UTC)
        slightly = event(occurred_at=(now + timedelta(minutes=4)).isoformat())
        far = event(occurred_at=(now + timedelta(minutes=6)).isoformat())
        assert (await send(ada, slightly)).status_code == 202
        assert (await send(ada, far)).status_code == 422

    @pytest.mark.parametrize("raw", ["NaN", "Infinity", "1e999", "[" * 3000 + "]" * 3000])
    async def test_json_that_postgres_cannot_hold(self, ada: Member, raw: str) -> None:
        body = json.dumps({"events": [event(properties={"a": "RAW"})]}).replace('"RAW"', raw)
        response = await ada.client.post(
            EVENTS, content=body, headers=ada.csrf | {"content-type": "application/json"}
        )
        assert response.status_code == 422

    async def test_unknown_fields_are_refused_even_with_broken_names(self, ada: Member) -> None:
        assert (await send(ada, event(**{"\ud800": 1}))).status_code == 422

    async def test_properties_come_back_unchanged(self, ada: Member) -> None:
        properties = {"text": "żółć 🎉 \\u0000", "n": [1, 2.5, None, True], "deep": {"a": {"b": 1}}}
        await send(ada, event(properties=properties))
        response = await ada.client.get(EVENTS)
        assert response.json()["events"][0]["properties"] == properties

    async def test_session_ingestion_needs_the_csrf_token(self, ada: Member) -> None:
        response = await ada.client.post(EVENTS, json={"events": [event()]})
        assert response.status_code == 403

    async def test_oversized_body(self, ada: Member) -> None:
        response = await send(ada, event(properties={"a": "x" * 1_100_000}))
        assert response.status_code == 413


class TestKeys:
    async def test_a_key_can_send_but_not_read_or_manage(
        self, ada: Member, machine: AsyncClient
    ) -> None:
        headers = {"Authorization": f"Bearer {(await create_key(ada))['key']}"}
        sent = await machine.post(EVENTS, json={"events": [event()]}, headers=headers)
        assert sent.status_code == 202
        assert len(await listed(ada)) == 1
        for path in (EVENTS, SUMMARY, KEYS):
            assert (await machine.get(path, headers=headers)).status_code == 401
        created = await machine.post(KEYS, json={"name": "x"}, headers=headers)
        assert created.status_code == 401

    async def test_a_key_is_shown_once_and_stored_as_a_hash(
        self, app: FastAPI, ada: Member
    ) -> None:
        created = await create_key(ada)
        keys = await ada.client.get(KEYS)
        assert [k["id"] for k in keys.json()] == [created["id"]]
        assert created["key"] not in keys.text
        assert created["key"].startswith(created["prefix"])
        database: Database = app.state.database
        async with database.session() as session:
            row = str((await session.execute(text("SELECT * FROM telemetry_ingest_keys"))).one())
        assert created["key"] not in row

    async def test_a_revoked_key_stops_working(self, ada: Member, machine: AsyncClient) -> None:
        created = await create_key(ada)
        headers = {"Authorization": f"Bearer {created['key']}"}
        for _ in range(2):  # revoking twice is harmless
            revoked = await ada.client.delete(f"{KEYS}/{created['id']}", headers=ada.csrf)
            assert revoked.status_code == 204
        response = await machine.post(EVENTS, json={"events": [event()]}, headers=headers)
        assert response.status_code == 401
        assert (await ada.client.get(KEYS)).json()[0]["revoked_at"] is not None

    @pytest.mark.parametrize("value", ["Bearer ik_wrong", "Bearer", "Basic abc", ""])
    async def test_a_bad_key_never_falls_back_to_the_session(self, ada: Member, value: str) -> None:
        response = await ada.client.post(
            EVENTS, json={"events": [event()]}, headers=ada.csrf | {"Authorization": value}
        )
        assert response.status_code == 401

    async def test_managing_keys_needs_the_csrf_token(self, ada: Member) -> None:
        created = await create_key(ada)
        assert (await ada.client.post(KEYS, json={"name": "x"})).status_code == 403
        assert (await ada.client.delete(f"{KEYS}/{created['id']}")).status_code == 403

    @pytest.mark.parametrize("name", ["", "   ", "x" * 101, "a\x00b"])
    async def test_key_names_are_checked(self, ada: Member, name: str) -> None:
        response = await ada.client.post(KEYS, json={"name": name}, headers=ada.csrf)
        assert response.status_code == 422


class TestIsolation:
    async def test_nobody_sees_another_users_data(self, ada: Member, grace: Member) -> None:
        await send(ada, event(), event())
        await create_key(ada)
        assert await listed(grace) == []
        assert (await grace.client.get(SUMMARY)).json()["rows"] == []
        assert (await grace.client.get(KEYS)).json() == []
        page = await ada.client.get(EVENTS, params={"limit": 1})
        assert await listed(grace, cursor=page.json()["next_cursor"]) == []

    async def test_nobody_revokes_another_users_key(
        self, ada: Member, grace: Member, machine: AsyncClient
    ) -> None:
        created = await create_key(ada)
        response = await grace.client.delete(f"{KEYS}/{created['id']}", headers=grace.csrf)
        assert response.status_code == 404
        headers = {"Authorization": f"Bearer {created['key']}"}
        sent = await machine.post(EVENTS, json={"events": [event()]}, headers=headers)
        assert sent.status_code == 202


class TestList:
    async def test_pages_cover_everything_once_even_with_equal_times(self, ada: Member) -> None:
        same_moment = [event() for _ in range(5)]
        older = [event(occurred_at=(NOW - timedelta(hours=1)).isoformat()) for _ in range(2)]
        await send(ada, *same_moment, *older)

        seen: list[str] = []
        cursor: str | None = None
        while True:
            params = {"limit": 3} | ({"cursor": cursor} if cursor else {})
            page = (await ada.client.get(EVENTS, params=params)).json()
            seen += [item["event_id"] for item in page["events"]]
            cursor = page["next_cursor"]
            if cursor is None:
                break
        assert len(seen) == len(set(seen)) == 7
        assert set(seen[5:]) == {item["event_id"] for item in older}

    async def test_filters(self, ada: Member) -> None:
        old = event(name="signup", occurred_at=(NOW - timedelta(days=2)).isoformat())
        new = event(name="signup")
        await send(ada, old, new, event(name="other"))
        assert await listed(ada, name="signup") == [new["event_id"], old["event_id"]]
        assert await listed(ada, end=(NOW - timedelta(days=1)).isoformat()) == [old["event_id"]]
        assert len(await listed(ada, start=(NOW - timedelta(days=1)).isoformat())) == 2
        # start is inclusive and end is exclusive
        assert len(await listed(ada, start=NOW.isoformat())) == 2
        assert len(await listed(ada, end=NOW.isoformat())) == 1

    @pytest.mark.parametrize(
        "params",
        [
            {"cursor": "nonsense"},
            {"cursor": "AAAA"},
            {"limit": 0},
            {"limit": 101},
            {"start": "yesterday"},
            {"start": "0001-01-01T00:00:00+14:00"},
            {"name": "a\x00b"},
        ],
    )
    async def test_bad_parameters(self, ada: Member, params: dict[str, Any]) -> None:
        assert (await ada.client.get(EVENTS, params=params)).status_code == 422


class TestSummary:
    async def test_counts_by_name_and_utc_period(self, ada: Member) -> None:
        await send(
            ada,
            event(name="a", occurred_at="2026-03-01T10:05:00Z"),
            event(name="a", occurred_at="2026-03-01T10:55:00Z"),
            event(name="b", occurred_at="2026-03-01T10:30:00Z"),
            # 23:30 on 1 March in UTC, although it is already 2 March where it happened
            event(name="a", occurred_at="2026-03-02T05:15:00+05:45"),
            event(name="a", occurred_at="2026-03-02T00:00:00Z"),
        )
        window = {"start": "2026-03-01T00:00:00Z", "end": "2026-03-03T00:00:00Z"}

        async def rows(bucket: str) -> list[tuple[str, str, int]]:
            response = await ada.client.get(SUMMARY, params=window | {"bucket": bucket})
            return [(r["bucket"], r["name"], r["count"]) for r in response.json()["rows"]]

        assert await rows("day") == [
            ("2026-03-01T00:00:00Z", "a", 3),
            ("2026-03-01T00:00:00Z", "b", 1),
            ("2026-03-02T00:00:00Z", "a", 1),
        ]
        assert await rows("hour") == [
            ("2026-03-01T10:00:00Z", "a", 2),
            ("2026-03-01T10:00:00Z", "b", 1),
            ("2026-03-01T23:00:00Z", "a", 1),
            ("2026-03-02T00:00:00Z", "a", 1),
        ]

    @pytest.mark.parametrize(
        "params",
        [
            {"bucket": "minute"},
            {"start": "2026-03-02T00:00:00Z", "end": "2026-03-01T00:00:00Z"},
            {"start": "2026-01-01T00:00:00Z", "end": "2026-03-01T00:00:00Z", "bucket": "hour"},
            {"end": "0001-01-01T00:00:00Z"},
        ],
    )
    async def test_bad_ranges(self, ada: Member, params: dict[str, str]) -> None:
        assert (await ada.client.get(SUMMARY, params=params)).status_code == 422


class TestSignedInPage:
    async def test_shows_the_count_for_the_last_day(self, ada: Member) -> None:
        old = event(occurred_at=(NOW - timedelta(hours=25)).isoformat())
        await send(ada, old, *(event() for _ in range(3)))
        assert "<dd>3</dd>" in (await ada.client.get("/app")).text


class TestRateLimit:
    @pytest.fixture
    def settings(self, settings: Settings) -> Settings:
        return settings.model_copy(update={"ingest_requests_per_owner_per_minute": 1})

    async def test_ingestion_is_limited_per_owner(self, ada: Member, grace: Member) -> None:
        assert (await send(ada, event())).status_code == 202
        assert (await send(ada, event())).status_code == 429
        assert (await send(grace, event())).status_code == 202


class TestLogs:
    @pytest.fixture
    def settings(self, settings: Settings) -> Settings:
        return settings.model_copy(update={"log_level": "DEBUG"})

    async def test_keys_and_properties_never_reach_the_logs(
        self, ada: Member, machine: AsyncClient, caplog: pytest.LogCaptureFixture
    ) -> None:
        key = (await create_key(ada))["key"]
        private = event(properties={"note": "very private"})
        headers = {"Authorization": f"Bearer {key}"}
        await machine.post(EVENTS, json={"events": [private]}, headers=headers)
        await ada.client.get(EVENTS)
        logs = json.dumps([record.getMessage() for record in caplog.records])
        assert EVENTS in logs
        assert key not in logs
        assert "very private" not in logs
