"""Alembic environment: runs as the schema owner and manages the app schema only."""

import asyncio
from collections.abc import MutableMapping
from typing import Literal

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

import procurement.db.models  # noqa: F401  (registers the tables)
from procurement.config import get_settings
from procurement.db.base import APP_SCHEMA, Base, asyncpg_url

target_metadata = Base.metadata


def include_name(
    name: str | None,
    type_: str,
    parent_names: MutableMapping[
        Literal["schema_name", "table_name", "schema_qualified_table_name"], str | None
    ],
) -> bool:
    """Never look at the erp, rag, langgraph or public schemas."""
    return name == APP_SCHEMA if type_ == "schema" else True


def run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_schemas=True,
        include_name=include_name,
        version_table_schema=APP_SCHEMA,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    engine = create_async_engine(asyncpg_url(get_settings().dsn("admin")), poolclass=NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("offline migrations are not supported")
asyncio.run(run_online())
