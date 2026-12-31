"""Runs against real Postgres and Redis. `make services` starts both."""

import asyncio

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import make_url, text

from relay.core.db import Base, Database
from tests.conftest import DATABASE_URL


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
    tables = ", ".join(f'"{table}"' for table in Base.metadata.tables)
    if tables:
        async with database.session() as session:
            await session.execute(text(f"TRUNCATE {tables} CASCADE"))
            await session.commit()
    await app.state.redis.flushdb()
