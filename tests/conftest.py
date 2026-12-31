import os
from collections.abc import AsyncIterator

import pytest
from argon2 import PasswordHasher as Argon2
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from relay.core.config import Environment, Settings
from relay.core.security import PasswordHasher
from relay.main import create_app

BASE_URL = "http://relay.example"
DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://relay:relay@localhost:5432/relay_test"
)
REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")

# Real costs would take up most of the test run. test_security.py pins the real ones.
CHEAP_COSTS = Argon2(time_cost=1, memory_cost=8, parallelism=1)


@pytest.fixture
def settings() -> Settings:
    return Settings(
        environment=Environment.TEST,
        database_url=SecretStr(DATABASE_URL),
        redis_url=SecretStr(REDIS_URL),
    )


@pytest.fixture
async def app(settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(settings, passwords=PasswordHasher(CHEAP_COSTS))
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE_URL) as client:
        yield client
