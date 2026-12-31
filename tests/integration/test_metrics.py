import re

from httpx import AsyncClient
from pydantic import SecretStr

from relay.core.config import Settings
from tests.integration.conftest import Member
from tests.integration.test_health import client_with


async def test_requests_are_counted_by_route_template(ada: Member) -> None:
    client = ada.client
    await client.delete(
        "/api/v1/telemetry/keys/0192f0c1-2b3c-7d4e-8f50-123456789abc", headers=ada.csrf
    )
    await client.get("/api/raw-unknown-path")
    await client.get("/static/css/app.css")
    await client.request("BREW", "/healthz")

    body = (await client.get("/metrics")).text
    routes = set(re.findall(r'route="([^"]*)"', body))
    assert routes == {
        "/api/v1/auth/register",
        "/api/v1/telemetry/keys/{key_id}",
        "/healthz",
        "/static",
        "unmatched",
    }
    assert 'method="OTHER"' in body
    assert "BREW" not in body
    assert "http_request_duration_seconds_bucket" in body


async def test_server_errors_are_counted(settings: Settings) -> None:
    url = "postgresql+asyncpg://relay:relay@localhost:1/relay"
    async with client_with(settings, database_url=url) as client:
        assert (await client.get("/readyz")).status_code == 503
        body = (await client.get("/metrics")).text
    assert 'http_request_errors_total{method="GET",route="/readyz"} 1.0' in body


async def test_a_configured_token_is_required(settings: Settings) -> None:
    protected = settings.model_copy(update={"metrics_token": SecretStr("scrape-token")})
    async with client_with(protected) as client:
        await expect(client, 401)
        await expect(client, 401, "Bearer wrong")
        await expect(client, 200, "Bearer scrape-token")


async def expect(client: AsyncClient, status: int, authorization: str = "") -> None:
    response = await client.get("/metrics", headers={"authorization": authorization})
    assert response.status_code == status
