"""HTTP app and entry point shared by the MCP servers."""

import uvicorn
from fastmcp import FastMCP
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from procurement.mcp_servers.common.auth import OPEN_PATH, BearerAuthMiddleware


def add_health_route(server: FastMCP) -> None:
    @server.custom_route(OPEN_PATH, methods=["GET"])
    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"ok": True})


def http_app(server: FastMCP, token: str) -> Starlette:
    """Streamable HTTP at /mcp behind the bearer check. Stateless: every call stands alone."""
    return server.http_app(
        path="/mcp",
        stateless_http=True,
        middleware=[Middleware(BearerAuthMiddleware, token=token)],
    )


def serve(server: FastMCP, token: str, port: int) -> None:
    uvicorn.run(http_app(server, token), host="0.0.0.0", port=port, log_level="info")
