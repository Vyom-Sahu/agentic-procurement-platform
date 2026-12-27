"""supplier-api MCP server: a thin client of the supplier portal.

Every tool makes exactly one upstream call. Retrying is the caller's decision.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

import httpx
from fastmcp import FastMCP
from pydantic import Field

from procurement.audit.service import AuditService
from procurement.config import Settings, get_settings
from procurement.db.base import create_engine
from procurement.mcp_servers.common.audit import ToolAudit
from procurement.mcp_servers.common.errors import ToolExecutionError
from procurement.mcp_servers.common.http import add_health_route, serve

TIMEOUT_S = 10.0

QuoteRef = Annotated[str, Field(pattern=r"^[A-Za-z0-9-]{1,50}$")]


async def _get(client: httpx.AsyncClient, path: str, **params: str | int) -> Any:
    try:
        response = await client.get(path, params=params)
        response.raise_for_status()
    except httpx.TimeoutException as error:
        raise ToolExecutionError("upstream_timeout", "the supplier portal timed out") from error
    except httpx.HTTPStatusError as error:
        status = error.response.status_code
        raise ToolExecutionError(
            "upstream_http", f"the supplier portal answered {status}", status
        ) from error
    except httpx.HTTPError as error:
        raise ToolExecutionError("upstream_http", "the supplier portal is unreachable") from error
    try:
        return response.json()
    except ValueError as error:
        raise ToolExecutionError(
            "upstream_malformed", "the supplier portal sent invalid JSON"
        ) from error


def build_server(settings: Settings, client: httpx.AsyncClient | None = None) -> FastMCP:
    engine = create_engine("audit", settings)
    audit = ToolAudit(AuditService(engine), "supplier-api")
    portal = client or httpx.AsyncClient(base_url=settings.portal_base_url, timeout=TIMEOUT_S)

    @asynccontextmanager
    async def lifespan(_: FastMCP) -> AsyncIterator[None]:
        async with portal:
            yield
        await engine.dispose()

    server = FastMCP("supplier-api", lifespan=lifespan)
    add_health_route(server)

    @server.tool
    async def get_catalog(supplier_id: int) -> dict[str, Any]:
        """List the products a supplier offers, with unit price, minimum order and stock."""
        async with audit.call("get_catalog", supplier_id=supplier_id):
            items = await _get(portal, f"/suppliers/{supplier_id}/catalog")
            return {"supplier_id": supplier_id, "items": items}

    @server.tool
    async def get_delivery_estimate(supplier_id: int, sku: str) -> dict[str, Any]:
        """Return the supplier's current delivery estimate in days for one product."""
        async with audit.call("get_delivery_estimate", supplier_id=supplier_id, sku=sku):
            estimate: dict[str, Any] = await _get(
                portal, "/delivery-estimates", supplier_id=supplier_id, sku=sku
            )
            return estimate

    @server.tool
    async def get_quote_status(ref: QuoteRef) -> dict[str, Any]:
        """Return the status of a quote request by its reference."""
        async with audit.call("get_quote_status", ref=ref):
            status: dict[str, Any] = await _get(portal, f"/quotes/{ref}/status")
            return status

    return server


def main() -> None:
    settings = get_settings()
    serve(build_server(settings), settings.require("mcp_supplier_token"), settings.mcp_port)


if __name__ == "__main__":
    main()
