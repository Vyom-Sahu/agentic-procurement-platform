"""The real MCP servers and the supplier portal, served on ephemeral ports."""

import asyncio
import contextlib
import socket
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
import uvicorn

from procurement.config import get_settings
from procurement.enterprise.supplier_portal.app import create_app as create_portal
from procurement.mcp_servers.common.http import http_app
from procurement.mcp_servers.documents.server import build_server as documents_server
from procurement.mcp_servers.erp_sql.server import build_server as erp_server
from procurement.mcp_servers.supplier_api.server import build_server as supplier_server
from procurement.tools.mcp_client import get_loader


class _Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        """Leave signal handling to pytest."""
        yield


class LocalServer:
    def __init__(self, app: Any) -> None:
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        # Connections made before the server is up wait in the listener's queue.
        self._socket.listen()
        self.url = f"http://127.0.0.1:{self._socket.getsockname()[1]}"
        self._server = _Server(uvicorn.Config(app, log_level="warning"))
        self._task = asyncio.create_task(self._server.serve([self._socket]))

    async def stop(self) -> None:
        self._server.should_exit = True
        await self._task
        self._socket.close()


class Servers(dict[str, LocalServer]):
    async def stop(self, name: str) -> None:
        await self.pop(name).stop()


@asynccontextmanager
async def running_servers(
    monkeypatch: pytest.MonkeyPatch, portal_failures: str = ""
) -> AsyncIterator[Servers]:
    """Start portal and MCP servers and point the settings at them."""
    monkeypatch.setenv("TOOL_RETRY_BACKOFF_S", "0.01")
    servers = Servers(portal=LocalServer(create_portal(portal_failures)))
    monkeypatch.setenv("PORTAL_BASE_URL", servers["portal"].url)
    get_settings.cache_clear()
    settings = get_settings()
    for name, prefix, build in (
        ("erp-sql", "MCP_ERP", erp_server),
        ("documents", "MCP_DOCS", documents_server),
        ("supplier-api", "MCP_SUPPLIER", supplier_server),
    ):
        token = settings.require(f"{prefix.lower()}_token")
        servers[name] = LocalServer(http_app(build(settings), token))
        monkeypatch.setenv(f"{prefix}_URL", f"{servers[name].url}/mcp")
    get_settings.cache_clear()
    get_loader.cache_clear()
    try:
        yield servers
    finally:
        await asyncio.gather(*(server.stop() for server in servers.values()))
        get_loader.cache_clear()
