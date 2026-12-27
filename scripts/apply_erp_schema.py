"""Apply db/erp/schema.sql as the schema owner."""

import asyncio
from pathlib import Path

import asyncpg

from procurement.config import get_settings

SCHEMA = Path(__file__).resolve().parents[1] / "db" / "erp" / "schema.sql"


async def main() -> None:
    connection = await asyncpg.connect(get_settings().dsn("admin"))
    try:
        await connection.execute("SET client_min_messages = warning")
        await connection.execute(SCHEMA.read_text(encoding="utf-8"))
    finally:
        await connection.close()
    print("erp schema applied")


if __name__ == "__main__":
    asyncio.run(main())
