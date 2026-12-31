"""Request IDs, error bodies, body limits and logs, checked without any database."""

import io
import json
import logging
from collections.abc import AsyncIterator, Callable

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import BaseModel

from relay.core.config import Settings


class Secretive(BaseModel):
    password: int


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"max_body_bytes": 1024})


@pytest.fixture(autouse=True)
def extra_routes(app: FastAPI) -> None:
    @app.get("/api/test/items/{item_id}")
    async def item(item_id: str) -> str:
        return item_id

    @app.get("/api/test/crash")
    async def crash() -> None:
        raise RuntimeError("secret detail")

    @app.post("/api/test/body")
    async def body(payload: Secretive) -> None: ...


type ReadLogs = Callable[[], list[dict[str, object]]]


@pytest.fixture
def read_logs(app: FastAPI) -> ReadLogs:
    # pytest swaps sys.stdout between setup and the test, so log to a buffer of our own.
    buffer = io.StringIO()
    handler = logging.getLogger().handlers[0]
    assert isinstance(handler, logging.StreamHandler)
    handler.setStream(buffer)

    def read() -> list[dict[str, object]]:
        lines = [json.loads(line) for line in buffer.getvalue().splitlines()]
        return [line for line in lines if line["logger"] != "httpx"]  # the test client's own log

    return read


async def test_liveness_needs_no_dependencies(client: AsyncClient) -> None:
    response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_unexpected_errors_carry_the_request_id_and_hide_the_cause(
    client: AsyncClient, read_logs: ReadLogs
) -> None:
    response = await client.get("/api/test/crash")
    request_id = response.headers["x-request-id"]

    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["request_id"] == request_id
    assert "secret detail" not in response.text
    assert "default-src 'none'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "no-store"

    failures = [line for line in read_logs() if line["event"] == "request_failed"]
    assert [line["request_id"] for line in failures] == [request_id]
    assert failures[0]["exception"] == "builtins.RuntimeError"


async def test_logs_use_route_templates_and_never_raw_urls(
    client: AsyncClient, read_logs: ReadLogs
) -> None:
    await client.get("/api/test/items/raw-value?q=raw-query")
    await client.get("/api/no-such-raw-path")

    lines = read_logs()
    routes = [line["route"] for line in lines if line["event"] == "request"]
    assert routes == ["/api/test/items/{item_id}", "unmatched"]
    assert "raw-" not in json.dumps(lines)


async def test_validation_errors_never_echo_the_input(client: AsyncClient) -> None:
    response = await client.post("/api/test/body", json={"password": "hunter2"})
    assert response.status_code == 422
    problem = response.json()
    assert problem["code"] == "validation-failed"
    assert problem["errors"][0]["field"] == "password"
    assert "hunter2" not in response.text


async def test_unknown_api_paths_use_the_same_problem_shape(client: AsyncClient) -> None:
    response = await client.get("/api/nope")
    assert response.status_code == 404
    assert response.json() == {
        "type": "about:blank",
        "title": "Not Found",
        "status": 404,
        "detail": "Not Found",
        "code": "not-found",
        "request_id": response.headers["x-request-id"],
        "errors": [],
    }


async def test_oversized_bodies_are_refused(client: AsyncClient) -> None:
    response = await client.post("/api/test/body", content=b"x" * 1025)
    assert response.status_code == 413
    assert response.json()["code"] == "payload-too-large"


async def test_oversized_chunked_bodies_are_refused(client: AsyncClient) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(3):
            yield b"x" * 512

    response = await client.post("/api/test/body", content=chunks())
    assert "content-length" not in response.request.headers
    assert response.status_code == 413


async def test_security_headers(client: AsyncClient) -> None:
    response = await client.get("/healthz")
    assert "default-src 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
