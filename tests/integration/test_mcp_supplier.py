import asyncio
import json
import socket
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
import uvicorn
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from mcp_helpers import audit_rows, call, check_bearer_and_health, failure

from procurement.config import get_settings
from procurement.enterprise.supplier_portal.app import DATA_FILE, create_app
from procurement.mcp_servers.supplier_api.server import TIMEOUT_S, build_server

PORTAL_DATA = json.loads(DATA_FILE.read_text())
SKU = "LAP-BIZ-14"


@pytest.fixture
async def portal_url() -> AsyncIterator[str]:
    """The mock portal on a real socket: client timeouts do not work over an ASGI transport."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        # Connections made before the server is up wait in the listener's queue.
        listener.listen()
        config = uvicorn.Config(create_app("", timeout_delay_s=1.0), log_level="warning")
        server = uvicorn.Server(config)
        serving = asyncio.create_task(server.serve([listener]))
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        server.should_exit = True
        await serving


@pytest.fixture
def requests_seen() -> list[str]:
    return []


@pytest.fixture
def server(database: str, portal_url: str, requests_seen: list[str]) -> Callable[..., FastMCP]:
    def build(inject: str | None = None) -> FastMCP:
        async def count(request: httpx.Request) -> None:
            requests_seen.append(request.url.path)

        client = httpx.AsyncClient(
            base_url=portal_url,
            timeout=0.3,
            headers={"X-Inject-Fail": inject} if inject else {},
            event_hooks={"request": [count]},
        )
        return build_server(get_settings(), client)

    return build


async def test_tools_return_the_portal_data(
    server: Callable[..., FastMCP], requests_seen: list[str]
) -> None:
    async with Client(server()) as client:
        catalog = await call(client, "get_catalog", supplier_id=1)
        estimate = await call(client, "get_delivery_estimate", supplier_id=1, sku=SKU)
        ref, status = next(iter(PORTAL_DATA["quotes"].items()))
        quote = await call(client, "get_quote_status", ref=ref)
    assert catalog == {"supplier_id": 1, "items": PORTAL_DATA["catalog"]["1"]}
    expected: dict[str, Any] = PORTAL_DATA["delivery_estimates"]["1"][SKU]
    assert estimate == {"supplier_id": 1, "sku": SKU, **expected}
    assert quote == {"ref": ref, "status": status}
    assert len(requests_seen) == 3


@pytest.mark.parametrize(
    ("inject", "error_type", "status"),
    [
        ("503", "upstream_http", 503),
        ("timeout", "upstream_timeout", None),
        ("malformed", "upstream_malformed", None),
    ],
)
async def test_portal_failures_are_typed_and_not_retried(
    server: Callable[..., FastMCP],
    requests_seen: list[str],
    inject: str,
    error_type: str,
    status: int | None,
) -> None:
    async with Client(server(inject)) as client:
        error = await failure(client, "get_delivery_estimate", supplier_id=1, sku=SKU)
    assert (error["error_type"], error["status"]) == (error_type, status)
    assert requests_seen == ["/delivery-estimates"]


async def test_unknown_supplier_and_unreachable_portal(
    server: Callable[..., FastMCP], database: str
) -> None:
    async with Client(server()) as client:
        missing = await failure(client, "get_catalog", supplier_id=999)
    assert (missing["error_type"], missing["status"]) == ("upstream_http", 404)
    nobody = httpx.AsyncClient(base_url="http://127.0.0.1:1")
    async with Client(build_server(get_settings(), nobody)) as client:
        down = await failure(client, "get_catalog", supplier_id=1)
    assert (down["error_type"], down["status"]) == ("upstream_http", None)


async def test_quote_reference_cannot_change_the_upstream_path(
    server: Callable[..., FastMCP], requests_seen: list[str]
) -> None:
    async with Client(server()) as client:
        with pytest.raises(ToolError):
            await client.call_tool("get_quote_status", {"ref": "../suppliers/1/catalog?x="})
    assert requests_seen == []


async def test_one_audit_row_per_call(server: Callable[..., FastMCP], database: str) -> None:
    before = len(await audit_rows(database, "supplier-api"))
    async with Client(server()) as client:
        await call(client, "get_catalog", supplier_id=1)
        await failure(client, "get_catalog", supplier_id=999)
    rows = (await audit_rows(database, "supplier-api"))[before:]
    assert [(row["resource"], row["details"]["ok"]) for row in rows] == [
        ("get_catalog", True),
        ("get_catalog", False),
    ]
    assert rows[1]["details"]["error_type"] == "upstream_http"


async def test_bearer_health_and_default_timeout(server: Callable[..., FastMCP]) -> None:
    await check_bearer_and_health(server())
    assert TIMEOUT_S == 10.0
