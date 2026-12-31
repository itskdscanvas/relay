"""Runs against real Postgres and Redis. `make services` starts both."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import make_url

from relay.core.db import Base, Database
from tests.conftest import BASE_URL, DATABASE_URL


def alembic_config(url: str = DATABASE_URL) -> Config:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


async def recreate_database(name: str) -> None:
    if not name.endswith("_test"):
        raise RuntimeError(f"Refusing to drop {name!r}: test databases must end in _test")
    url = make_url(DATABASE_URL)
    connection = await asyncpg.connect(
        host=url.host, port=url.port, user=url.username, password=url.password, database="postgres"
    )
    try:
        await connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await connection.execute(f'CREATE DATABASE "{name}"')
    finally:
        await connection.close()


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> None:
    name = make_url(DATABASE_URL).database
    assert name
    asyncio.run(recreate_database(name))
    command.upgrade(alembic_config(), "head")


@pytest.fixture(autouse=True)
async def clean_state(app: FastAPI) -> None:
    database: Database = app.state.database
    async with database.session() as session:
        # Children first. DELETE is much faster than TRUNCATE on tables with a few rows.
        for table in reversed(Base.metadata.sorted_tables):
            await session.execute(table.delete())
        await session.commit()
    await app.state.redis.flushdb()


PASSWORD = "correct horse battery"


@dataclass
class Member:
    """A signed-in user with their own cookie jar."""

    email: str
    client: AsyncClient
    csrf: dict[str, str]


async def sign_up(client: AsyncClient, email: str) -> Member:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": PASSWORD, "password_confirmation": PASSWORD},
    )
    assert response.status_code == 201, response.text
    return Member(email, client, {"X-CSRF-Token": response.json()["csrf_token"]})


@pytest.fixture
async def ada(client: AsyncClient) -> Member:
    return await sign_up(client, "ada@example.com")


@pytest.fixture
async def grace(app: FastAPI) -> AsyncIterator[Member]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE_URL) as client:
        yield await sign_up(client, "grace@example.com")
