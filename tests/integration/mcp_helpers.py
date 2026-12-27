"""Helpers shared by the MCP server tests."""

import json
from typing import Any

import asyncpg
import httpx
import pytest
from conftest import superuser_dsn
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from procurement.mcp_servers.common.http import http_app

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}


async def call(client: Client[Any], tool: str, **arguments: Any) -> dict[str, Any]:
    result = await client.call_tool(tool, arguments)
    payload: dict[str, Any] = json.loads(result.content[0].text)
    return payload


async def failure(client: Client[Any], tool: str, **arguments: Any) -> dict[str, Any]:
    """Call a tool that must fail and return its typed error."""
    with pytest.raises(ToolError) as caught:
        await client.call_tool(tool, arguments)
    payload: dict[str, Any] = json.loads(str(caught.value))
    return payload


async def audit_rows(database: str, chain_id: str) -> list[dict[str, Any]]:
    connection = await asyncpg.connect(superuser_dsn(database))
    try:
        rows = await connection.fetch(
            "SELECT canonical FROM app.audit_log WHERE chain_id = $1 ORDER BY chain_seq", chain_id
        )
    finally:
        await connection.close()
    return [json.loads(row["canonical"]) for row in rows]


async def check_bearer_and_health(server: FastMCP) -> None:
    app = http_app(server, "right-token")
    headers = {"Accept": "application/json, text/event-stream"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost", headers=headers
        ) as http,
    ):
        for wrong in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "right-token"}):
            assert (await http.post("/mcp", json=INITIALIZE, headers=wrong)).status_code == 401
        right = {"Authorization": "Bearer right-token"}
        assert (await http.post("/mcp", json=INITIALIZE, headers=right)).status_code == 200
        assert (await http.get("/health")).json() == {"ok": True}
        assert (await http.get("/health/")).status_code == 401
