from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from relay.core.config import Environment, Settings
from relay.main import create_app
from relay.modules.identity.public import _cookie_name

PRODUCTION = Settings(
    environment=Environment.PRODUCTION,
    secret_key=SecretStr("s" * 32),
    database_url=SecretStr("postgresql+asyncpg://relay:not-the-default@localhost:1/relay"),
    redis_url=SecretStr("redis://localhost:1/0"),
    metrics_token=SecretStr("m" * 32),
)


async def test_docs_are_hidden_and_https_is_enforced() -> None:
    app = create_app(PRODUCTION)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://x.example"
    ) as client:
        for path in ("/api/docs", "/api/openapi.json"):
            assert (await client.get(path)).status_code == 404
        response = await client.get("/healthz")
    assert "max-age" in response.headers["strict-transport-security"]


def test_session_cookie_is_host_bound() -> None:
    assert _cookie_name(PRODUCTION) == "__Host-session"
