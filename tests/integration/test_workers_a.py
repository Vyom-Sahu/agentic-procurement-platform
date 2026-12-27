from collections.abc import Awaitable, Callable
from typing import Any

import asyncpg
import pytest
from conftest import superuser_dsn
from graph_helpers import run_config, start_state
from servers import Servers

from procurement.orchestration.graph import build_graph
from procurement.orchestration.persistence import Persistence
from procurement.schemas.domain import InventoryStatus, PurchaseRequestView, Quotation
from procurement.tools.mcp_client import get_agent_tools
from samples import LAPTOPS, sample, unknown_pdf

Upload = Callable[..., Awaitable[str]]
StoreRequest = Callable[..., Awaitable[PurchaseRequestView]]


@pytest.fixture
def run(mcp_servers: Servers, persistence: Persistence) -> Callable[..., Awaitable[dict[str, Any]]]:
    async def invoke(request: PurchaseRequestView, scenario: str = "demo") -> dict[str, Any]:
        graph = build_graph(persistence.checkpointer, persistence.store)
        state: dict[str, Any] = await graph.ainvoke(start_state(request), run_config(scenario))
        return state

    return invoke


async def test_laptop_quotations_and_stock(
    run: Any, upload: Upload, store_request: StoreRequest, database: str
) -> None:
    request = await store_request()
    ids = [await upload(sample(entry), entry["supplier_id"], request.id) for entry in LAPTOPS]
    state = await run(request)

    extraction, stock = state["task_results"]["t1"], state["task_results"]["t2"]
    assert extraction.ok
    assert extraction.citations == ids
    assert all(isinstance(quote, Quotation) for quote in state["quotes"])
    assert [quote.supplier_id for quote in state["quotes"]] == [1, 2, 3, 4]
    assert len(extraction.usage) == 4
    assert {usage.source for usage in extraction.usage} == {"mcp:documents"}
    [warning] = extraction.warnings
    assert warning.startswith(f"quote:{ids[3]}:subtotal_mismatch:")

    connection = await asyncpg.connect(superuser_dsn(database))
    expected = await connection.fetchrow(
        "SELECT sum(on_hand) AS on_hand, sum(reorder_point) AS reorder_point, "
        "min(lead_time_days) AS lead_time FROM erp.inventory WHERE sku = $1",
        request.sku,
    )
    await connection.close()
    status = state["inventory"]
    assert (status.known, status.on_hand) == (True, expected["on_hand"])
    assert status.available is (expected["on_hand"] >= request.quantity)
    assert status.reorder_gap == expected["reorder_point"] - expected["on_hand"]
    assert status.lead_time_days == expected["lead_time"]
    assert request.sku not in status.alternates
    assert all(sku.startswith("LAP-") for sku in status.alternates)
    assert stock.warnings == []


async def test_rejected_sql_is_redrafted_once(
    run: Any, upload: Upload, store_request: StoreRequest
) -> None:
    request = await store_request()
    await upload(sample(LAPTOPS[0]), 1, request.id)
    state = await run(request, "guard-redraft")
    assert state["inventory"].known is True

    state = await run(request, "guard-reject-twice")
    assert state["inventory"] == InventoryStatus(known=False)
    result = state["task_results"]["t2"]
    assert (result.ok, result.warnings) == (True, ["inventory_unavailable:guard_rejected"])
    assert state["failure"] is None


async def test_one_unreadable_document_is_skipped(
    run: Any, upload: Upload, store_request: StoreRequest
) -> None:
    request = await store_request()
    unknown = await upload(unknown_pdf(), 4, request.id)
    for entry in LAPTOPS[:3]:
        await upload(sample(entry), entry["supplier_id"], request.id)
    state = await run(request)
    result = state["task_results"]["t1"]
    assert result.ok
    assert len(state["quotes"]) == 3
    assert result.warnings == [
        f"quote:{unknown}:skipped:unsupported_in_fake_mode",
        "attempts=1",
    ]


async def test_no_readable_document_fails_the_run(
    run: Any, upload: Upload, store_request: StoreRequest
) -> None:
    request = await store_request()
    for number in range(2):
        await upload(unknown_pdf(f"unknown {number}"), 1, request.id)
    state = await run(request)
    result = state["task_results"]["t1"]
    assert (result.ok, result.error) == (False, "no_quotes_extracted")
    assert state["failure"].reason == "extraction:no_quotes_extracted"


async def test_documents_server_down(
    run: Any, mcp_servers: Servers, store_request: StoreRequest
) -> None:
    await mcp_servers.stop("documents")
    state = await run(await store_request())
    result = state["task_results"]["t1"]
    assert (result.ok, result.error, result.warnings) == (False, "transport", ["attempts=3"])
    assert [error.reason for error in state["errors"]] == ["extraction:transport"]
    assert state["failure"].error_type == "transport"


async def test_erp_server_down(
    run: Any, mcp_servers: Servers, upload: Upload, store_request: StoreRequest
) -> None:
    await mcp_servers.stop("erp-sql")
    request = await store_request()
    await upload(sample(LAPTOPS[0]), 1, request.id)
    state = await run(request)
    assert state["inventory"] == InventoryStatus(known=False)
    assert state["task_results"]["t2"].warnings == ["inventory_unavailable:transport"]
    assert set(state["task_results"]) == {"t1", "t2", "t3", "t4"}
    assert state["failure"] is None


async def test_the_schema_card_fits_into_the_prompt(mcp_servers: Servers) -> None:
    [card_tool] = [t for t in await get_agent_tools("inventory") if t.name == "get_schema_card"]
    card = await card_tool.ainvoke({})
    assert "[truncated" not in card.text
