from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from relay.core.config import Settings
from relay.main import create_app
from tests.conftest import BASE_URL


@asynccontextmanager
async def client_with(settings: Settings, **broken: str) -> AsyncIterator[AsyncClient]:
    values = {name: SecretStr(url) for name, url in broken.items()}
    app = create_app(settings.model_copy(update=values))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url=BASE_URL) as client,
    ):
        yield client


async def test_ready_when_everything_is_up(client: AsyncClient) -> None:
    response = await client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "postgres": "ok", "redis": "ok"}


async def test_redis_being_down_is_degraded_not_failed(settings: Settings) -> None:
    async with client_with(settings, redis_url="redis://localhost:1/0") as client:
        response = await client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "degraded", "postgres": "ok", "redis": "degraded"}


async def test_not_ready_without_postgres(settings: Settings) -> None:
    url = "postgresql+asyncpg://relay:relay@localhost:1/relay"
    async with client_with(settings, database_url=url) as client:
        response = await client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["postgres"] == "unavailable"
