"""Apply db/rag/schema.sql.tmpl as the schema owner, with the configured embedding size."""

import asyncio
from pathlib import Path

import asyncpg

from procurement.config import get_settings

TEMPLATE = Path(__file__).resolve().parents[1] / "db" / "rag" / "schema.sql.tmpl"
# For the vector type, the type modifier is the number of dimensions.
_DIMENSION = """
    SELECT atttypmod FROM pg_attribute
    WHERE attrelid = 'rag.chunks'::regclass AND attname = 'embedding'
"""


async def main() -> None:
    settings = get_settings()
    schema = TEMPLATE.read_text(encoding="utf-8")
    schema = schema.replace("{EMBEDDING_DIM}", str(settings.embedding_dim))
    connection = await asyncpg.connect(settings.dsn("admin"))
    try:
        await connection.execute("SET client_min_messages = warning")
        await connection.execute(schema)
        existing = await connection.fetchval(_DIMENSION)
    finally:
        await connection.close()
    if existing != settings.embedding_dim:
        raise SystemExit(
            f"rag.chunks holds {existing}-dimensional embeddings but EMBEDDING_DIM is "
            f"{settings.embedding_dim}: drop the rag tables and ingest again"
        )
    print("rag schema applied")


if __name__ == "__main__":
    asyncio.run(main())
