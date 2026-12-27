"""Description of the ERP schema for the model that writes SQL."""

import time
from typing import Any

import asyncpg

from procurement.mcp_servers.erp_sql.rows import to_json_rows

CACHE_TTL_S = 300
SAMPLE_ROWS = 3
# The extraction cache is internal to the documents server and of no use for ERP questions.
HIDDEN_TABLES = ("quotation_extracts",)
GUIDANCE = (
    "Write one PostgreSQL SELECT. Qualify every table with the schema, for example erp.suppliers.",
    "Columns ending in _inr are amounts in Indian rupees. Rates are fractions between 0 and 1.",
    "erp.inventory has one row per sku and warehouse: sum on_hand over the warehouses.",
    "At most 200 rows are returned, so aggregate or filter in SQL.",
)
_COLUMNS = """
    SELECT table_name, column_name, data_type
    FROM information_schema.columns
    WHERE table_schema = 'erp' AND table_name <> ALL($1::text[])
    ORDER BY table_name, ordinal_position
"""
_FOREIGN_KEYS = """
    SELECT conrelid::regclass::text AS source, confrelid::regclass::text AS target,
           pg_get_constraintdef(oid) AS definition
    FROM pg_constraint
    WHERE contype = 'f' AND connamespace = 'erp'::regnamespace
    ORDER BY 1, 3
"""


class SchemaCard:
    """Builds the card on first use. A card with an empty table is not kept: seeding may follow."""

    def __init__(self) -> None:
        self._card: dict[str, Any] | None = None
        self._built_at = 0.0

    @property
    def cached(self) -> bool:
        return self._card is not None and time.monotonic() - self._built_at < CACHE_TTL_S

    async def get(self, pool: asyncpg.Pool) -> dict[str, Any]:
        if self._card is not None and self.cached:
            return self._card
        card = await self._build(pool)
        complete = card["tables"] and all(table["sample_rows"] for table in card["tables"])
        self._card, self._built_at = (card, time.monotonic()) if complete else (None, 0.0)
        return card

    @staticmethod
    async def _build(pool: asyncpg.Pool) -> dict[str, Any]:
        async with pool.acquire() as connection:
            columns: dict[str, list[str]] = {}
            for row in await connection.fetch(_COLUMNS, list(HIDDEN_TABLES)):
                description = f"{row['column_name']} {row['data_type']}"
                columns.setdefault(row["table_name"], []).append(description)
            tables = [
                {
                    "name": f"erp.{name}",
                    "columns": definitions,
                    "sample_rows": to_json_rows(
                        await connection.fetch(f'SELECT * FROM erp."{name}" LIMIT {SAMPLE_ROWS}')
                    ),
                }
                for name, definitions in columns.items()
            ]
            keys = [
                f"{row['source']}: {row['definition']}"
                for row in await connection.fetch(_FOREIGN_KEYS)
            ]
        return {"tables": tables, "foreign_keys": keys, "guidance": list(GUIDANCE)}
