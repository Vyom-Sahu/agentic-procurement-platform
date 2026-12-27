"""erp-sql MCP server. It holds only the read-only ERP credentials and the audit credentials."""

import hashlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import asyncpg
from fastmcp import FastMCP

from procurement.audit.service import AuditService
from procurement.config import Settings, get_settings
from procurement.db.base import create_engine
from procurement.mcp_servers.common.audit import ToolAudit
from procurement.mcp_servers.common.errors import ToolExecutionError
from procurement.mcp_servers.common.http import add_health_route, serve
from procurement.mcp_servers.erp_sql.guard import MAX_ROWS, GuardRejection, guard
from procurement.mcp_servers.erp_sql.rows import to_json_rows
from procurement.mcp_servers.erp_sql.schema_card import SchemaCard

# Averages over the last four reported quarters, weighted by the number of orders.
_PERFORMANCE = """
    WITH recent AS (
        SELECT * FROM erp.supplier_performance WHERE supplier_id = $1
        ORDER BY period DESC LIMIT 4
    )
    SELECT s.id AS supplier_id, s.name AS supplier_name,
           sum(r.on_time_rate * r.orders_count) / sum(r.orders_count) AS on_time_rate,
           sum(r.defect_rate * r.orders_count) / sum(r.orders_count) AS defect_rate,
           sum(r.avg_delay_days * r.orders_count) / sum(r.orders_count) AS avg_delay_days,
           sum(r.orders_count) AS orders_count,
           min(r.period) AS from_period, max(r.period) AS to_period
    FROM erp.suppliers s JOIN recent r ON r.supplier_id = s.id
    GROUP BY s.id, s.name
"""


def build_server(settings: Settings) -> FastMCP:
    engine = create_engine("audit", settings)
    audit = ToolAudit(AuditService(engine), "erp-sql")
    card = SchemaCard()
    pool: asyncpg.Pool

    @asynccontextmanager
    async def lifespan(_: FastMCP) -> AsyncIterator[None]:
        # The pool belongs to the running event loop, so it cannot be created any earlier.
        nonlocal pool
        dsn = settings.dsn("erp_readonly")
        async with asyncpg.create_pool(dsn, min_size=1, max_size=10) as pool:
            yield
        await engine.dispose()

    server = FastMCP("erp-sql", lifespan=lifespan)
    add_health_route(server)

    @server.tool
    async def get_schema_card() -> dict[str, Any]:
        """Describe the ERP tables, columns, keys and sample rows. Read this before writing SQL."""
        async with audit.call("get_schema_card") as outcome:
            result = await card.get(pool)
            outcome["rowcount"] = len(result["tables"])
            return result

    @server.tool
    async def run_select(sql: str, max_rows: int = MAX_ROWS) -> dict[str, Any]:
        """Run one read-only SELECT over the erp schema and return its rows as JSON."""
        sql_sha256 = hashlib.sha256(sql.encode("utf-8")).hexdigest()
        async with audit.call("run_select", sql_sha256=sql_sha256) as outcome:
            try:
                statement, cap = guard(sql, max_rows)
            except GuardRejection as error:
                raise ToolExecutionError("guard_rejected", str(error)) from error
            try:
                async with pool.acquire() as connection, connection.transaction(readonly=True):
                    records = await connection.fetch(statement)
            except asyncpg.QueryCanceledError as error:
                raise ToolExecutionError(
                    "statement_timeout", "the query took too long; add filters or aggregate"
                ) from error
            except (asyncpg.SyntaxOrAccessError, asyncpg.DataError) as error:
                # A wrong column or type: the model can fix this like a rejection.
                raise ToolExecutionError("guard_rejected", f"invalid query: {error}") from error
            rows = to_json_rows(records[:cap])
            outcome["rowcount"] = len(rows)
            return {"rows": rows, "rowcount": len(rows), "truncated": len(records) > cap}

    @server.tool
    async def supplier_performance(supplier_id: int) -> dict[str, Any]:
        """Return the delivery and quality record of one supplier over its last four quarters."""
        async with audit.call("supplier_performance", supplier_id=supplier_id) as outcome:
            records = await pool.fetch(_PERFORMANCE, supplier_id)
            outcome["rowcount"] = len(records)
            if not records:
                raise ToolExecutionError("not_found", f"no performance data for {supplier_id}")
            return to_json_rows(records)[0]

    return server


def main() -> None:
    settings = get_settings()
    serve(build_server(settings), settings.require("mcp_erp_token"), settings.mcp_port)


if __name__ == "__main__":
    main()
