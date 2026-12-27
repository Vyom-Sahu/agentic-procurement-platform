"""Create or upgrade the LangGraph checkpoint and store tables, as the schema owner."""

import asyncio

from procurement.config import get_settings, with_langgraph_search_path
from procurement.orchestration.persistence import build_persistence, connection_pool


async def main() -> None:
    settings = get_settings()
    dsn = with_langgraph_search_path(settings.dsn("admin"))
    async with connection_pool(dsn, max_size=2) as pool:
        persistence = build_persistence(pool, settings)
        await persistence.checkpointer.setup()
        await persistence.store.setup()
    print("langgraph checkpoint and store tables are ready")


if __name__ == "__main__":
    asyncio.run(main())
