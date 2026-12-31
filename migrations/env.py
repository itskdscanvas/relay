"""Alembic entry point.

This is the one place outside the modules that imports their models: autogenerate has to see
every table. Add an import here when a new module gets a models.py.
"""

import asyncio

from alembic import context
from sqlalchemy import Connection, pool
from sqlalchemy.ext.asyncio import create_async_engine

from relay.core.config import get_settings
from relay.core.db import Base
from relay.modules.identity import models as identity_models  # noqa: F401
from relay.modules.telemetry import models as telemetry_models  # noqa: F401


def database_url() -> str:
    override = context.config.get_main_option("sqlalchemy.url")
    return override or get_settings().database_url.get_secret_value()


def run_migrations(connection: Connection | None = None) -> None:
    context.configure(
        connection=connection,
        url=None if connection else database_url(),
        target_metadata=Base.metadata,
        literal_binds=connection is None,
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    engine = create_async_engine(database_url(), poolclass=pool.NullPool, hide_parameters=True)
    async with engine.connect() as connection:
        await connection.run_sync(run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations()
else:
    asyncio.run(run_online())
