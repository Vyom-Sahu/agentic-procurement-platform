"""Checkpointer and long-term store on Postgres.

Their tables are created once by scripts/setup_persistence.py. The application only checks that
they exist and never runs DDL.
"""

import inspect
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.store.postgres.aio import AsyncPostgresStore
from langgraph.store.postgres.base import PostgresIndexConfig
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel

from procurement.config import Settings
from procurement.embeddings import get_embeddings
from procurement.schemas import domain, planning

Pool = AsyncConnectionPool[AsyncConnection[DictRow]]

# Ids read through asyncpg are instances of this subclass of uuid.UUID.
DRIVER_UUID = ("asyncpg.pgproto.pgproto", "UUID")

CHECKPOINT_TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")
STORE_TABLES = ("store",)
SEMANTIC_STORE_TABLES = ("store_vectors",)


@dataclass(frozen=True)
class Persistence:
    checkpointer: AsyncPostgresSaver
    store: AsyncPostgresStore


def serializer() -> JsonPlusSerializer:
    """Only our own models may be rebuilt from a checkpoint, besides the built-in safe types and
    the UUID class of the database driver."""
    models = {
        (model.__module__, model.__name__)
        for module in (domain, planning)
        for _, model in inspect.getmembers(module, inspect.isclass)
        if issubclass(model, BaseModel) and model is not BaseModel
    }
    return JsonPlusSerializer(allowed_msgpack_modules=sorted(models | {DRIVER_UUID}))


def build_persistence(pool: Pool, settings: Settings) -> Persistence:
    index: PostgresIndexConfig | None = None
    if settings.store_semantic:
        index = {"dims": settings.embedding_dim, "embed": get_embeddings()}
    return Persistence(
        checkpointer=AsyncPostgresSaver(pool, serde=serializer()),
        store=AsyncPostgresStore(pool, index=index),
    )


@asynccontextmanager
async def connection_pool(dsn: str, *, max_size: int = 20) -> AsyncIterator[Pool]:
    pool: Pool = AsyncConnectionPool(
        dsn,
        min_size=1,
        max_size=max_size,
        open=False,
        # Both libraries need autocommit and rows as dictionaries.
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    async with pool:
        await pool.wait()
        yield pool


@asynccontextmanager
async def open_persistence(settings: Settings) -> AsyncIterator[Persistence]:
    async with connection_pool(settings.dsn("langgraph")) as pool:
        await _require_tables(pool, settings)
        yield build_persistence(pool, settings)


async def _require_tables(pool: Pool, settings: Settings) -> None:
    expected = [*CHECKPOINT_TABLES, *STORE_TABLES]
    if settings.store_semantic:
        expected += SEMANTIC_STORE_TABLES
    async with pool.connection() as connection:
        cursor = await connection.execute(
            "SELECT name FROM unnest(%s::text[]) AS name WHERE to_regclass(name) IS NULL",
            (expected,),
        )
        missing = [row["name"] for row in await cursor.fetchall()]
    if missing:
        raise RuntimeError(
            f"langgraph tables are missing ({', '.join(missing)}): run `make migrate`"
        )
