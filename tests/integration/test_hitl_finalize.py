import json
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from conftest import superuser_dsn
from runner_harness import Harness
from seed_erp import CHAIR_SKU, LAPTOP_SKU
from servers import Servers

from procurement.config import get_settings
from procurement.orchestration.nodes.finalize import Finalizer
from procurement.orchestration.ports import ns
from procurement.orchestration.runner import NoopObserver
from procurement.schemas.domain import ApprovalDecision
from samples import CHAIRS, LAPTOPS, changed_extraction, sample

PendingRun = Callable[..., Awaitable[UUID]]
APPROVE = ApprovalDecision(decision="approve", comment="fine")
CHAIR_REQUEST = {"category": "office-chairs", "sku": CHAIR_SKU, "quantity": 20}


@pytest.fixture
def new_run(
    mcp_servers: Servers, pending_run: PendingRun, store_request: Any, upload: Any
) -> Callable[..., Awaitable[UUID]]:
    async def create(entries: list[dict[str, Any]], **changes: Any) -> UUID:
        request = await store_request(**changes)
        for entry in entries:
            await upload(sample(entry), entry["supplier_id"], request.id)
        return await pending_run(request)

    return create


class Stored:
    """What a run left in the database."""

    def __init__(self, database: str, run_id: UUID) -> None:
        self._dsn, self._run_id = superuser_dsn(database), run_id

    async def _fetch(self, query: str, key: Any) -> list[Any]:
        connection = await asyncpg.connect(self._dsn)
        try:
            await connection.set_type_codec(
                "jsonb", encoder=str, decoder=json.loads, schema="pg_catalog"
            )
            return list(await connection.fetch(query, key))
        finally:
            await connection.close()

    async def decisions(self) -> list[Any]:
        query = "SELECT * FROM app.procurement_decisions WHERE run_id = $1"
        return await self._fetch(query, self._run_id)

    async def orders(self) -> list[Any]:
        query = "SELECT * FROM erp.purchase_orders WHERE run_id = $1 ORDER BY line_no"
        return await self._fetch(query, self._run_id)

    async def audit(self) -> list[str]:
        query = (
            "SELECT event_type FROM app.audit_log WHERE resource = $1 "
            "AND chain_id = 'orchestrator' AND event_type NOT LIKE 'run_%' ORDER BY chain_seq"
        )
        return [row["event_type"] for row in await self._fetch(query, str(self._run_id))]


async def test_approved_order(harness: Harness, new_run: Any, database: str) -> None:
    run_id = await new_run(LAPTOPS)
    graph = harness.real_graph()
    async with harness.runner(graph) as runner:
        await runner.execute_run(run_id)
        assert (await harness.run(run_id)).status == "awaiting_approval"
        [approval] = await harness.approvals(run_id)
        payload = approval.payload
        assert (payload["total_inr"], payload["budget_inr"]) == (989430.0, 1200000.5)
        assert payload["difference_inr"] == -210570.5
        assert (payload["over_budget"], payload["policy"]["approval_required"]) == (False, True)
        assert payload["summary"].endswith(
            "from Zentavo Compute Pvt. Ltd. for INR 9,89,430.00, within budget"
        )
        assert len(payload["comparison"]["rows"]) == 4
        stored = Stored(database, run_id)
        assert (await stored.decisions(), await stored.orders()) == ([], [])

        await runner.resume_run(run_id, APPROVE)
        config = runner.run_config(run_id, None, NoopObserver())
    assert (await harness.run(run_id)).status == "completed"
    [decision] = await stored.decisions()
    assert (decision["po_id"], decision["chosen_supplier_id"]) == (f"PO-{run_id}", 1)
    assert decision["recommendation"]["outcome"] == "approved"
    assert decision["recommendation"]["comment"] == "fine"
    orders = await stored.orders()
    assert [(row["po_id"], row["sku"], row["qty"], row["unit_price_inr"]) for row in orders] == [
        (f"PO-{run_id}-1", LAPTOP_SKU, 10, 82000),
        (f"PO-{run_id}-2", "PER-BAG-14", 10, 1850),
    ]
    assert await stored.audit() == ["decision", "po", "memory"]
    store = harness.persistence.store
    note = await store.aget(ns("supplier-notes", 1), str(run_id))
    assert note is not None
    assert note.value["text"].startswith("approved: 10 x LAP-BIZ-14 from Zentavo")
    state = (await graph.aget_state(config)).values
    preference = await store.aget(ns("requester-prefs", state["request"].requester_id), str(run_id))
    assert preference is not None

    # A crash after the last write replays the whole node.
    finalizer = Finalizer.from_settings(get_settings())
    await finalizer.finalize(state, config, store=store)
    assert len(await stored.decisions()) == 1
    assert await stored.orders() == orders
    assert await stored.audit() == ["decision", "po", "memory"]


async def test_rejected_order(harness: Harness, new_run: Any, database: str) -> None:
    run_id = await new_run(LAPTOPS[:2])
    async with harness.runner(harness.real_graph()) as runner:
        await runner.execute_run(run_id)
        rejection = ApprovalDecision(decision="reject", comment="too expensive")
        await runner.resume_run(run_id, rejection)
    assert (await harness.run(run_id)).status == "completed"
    stored = Stored(database, run_id)
    [decision] = await stored.decisions()
    assert decision["po_id"] is None
    assert decision["recommendation"]["outcome"] == "rejected"
    assert decision["recommendation"]["comment"] == "too expensive"
    assert await stored.orders() == []
    assert await stored.audit() == ["decision", "memory"]


async def test_vendor_part_number_still_gives_a_complete_order(
    harness: Harness, new_run: Any, database: str
) -> None:
    line = {"sku": "ZC-77", "description": "Laptop", "qty": 8, "unit_price": 80000.0}
    items = [{**line, "line_total": 640000.0}]
    changes = {"items": items, "subtotal": 640000.0, "tax": 115200.0, "total": 755200.0}
    run_id = await new_run(LAPTOPS[:1])
    async with (
        changed_extraction(database, LAPTOPS[0], **changes),
        harness.runner(harness.real_graph()) as runner,
    ):
        await runner.execute_run(run_id)
        await runner.resume_run(run_id, APPROVE)
    stored = Stored(database, run_id)
    [order] = await stored.orders()
    assert (order["sku"], order["qty"], order["unit_price_inr"]) == (LAPTOP_SKU, 10, 80000)
    [decision] = await stored.decisions()
    assert decision["total_inr"] == 944000
    warnings = decision["recommendation"]["warnings"]
    assert f"sku_not_matched:{LAPTOP_SKU}" in warnings
    assert "qty_mismatch:quoted=8:requested=10" in warnings


async def test_small_order_completes_without_approval(
    harness: Harness, new_run: Any, database: str
) -> None:
    run_id = await new_run(CHAIRS, scenario="small-order", budget_inr=300000.0, **CHAIR_REQUEST)
    async with harness.runner(harness.real_graph()) as runner:
        await runner.execute_run(run_id)
    assert (await harness.run(run_id)).status == "completed"
    assert await harness.approvals(run_id) == []
    [decision] = await Stored(database, run_id).decisions()
    assert decision["recommendation"]["outcome"] == "approved"
    assert len(await Stored(database, run_id).orders()) == 2


async def test_small_order_over_budget_needs_approval(harness: Harness, new_run: Any) -> None:
    run_id = await new_run(CHAIRS, scenario="over-budget", budget_inr=240000.0, **CHAIR_REQUEST)
    async with harness.runner(harness.real_graph()) as runner:
        await runner.execute_run(run_id)
    assert (await harness.run(run_id)).status == "awaiting_approval"
    [approval] = await harness.approvals(run_id)
    assert approval.payload["difference_inr"] == approval.payload["over_by_inr"] == 34232.0
    assert approval.payload["summary"].endswith("INR 34,232.00 (14.26%) over budget")
