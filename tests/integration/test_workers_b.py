from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from graph_helpers import run_config, start_state
from servers import Servers

from procurement.orchestration.graph import build_graph
from procurement.orchestration.persistence import Persistence
from procurement.orchestration.ports import ns
from procurement.schemas.domain import PurchaseRequestView
from samples import LAPTOPS, sample

Upload = Callable[..., Awaitable[str]]
StoreRequest = Callable[..., Awaitable[PurchaseRequestView]]


@pytest.fixture
async def run_laptops(
    mcp_servers: Servers, persistence: Persistence, upload: Upload, store_request: StoreRequest
) -> Callable[..., Awaitable[dict[str, Any]]]:
    async def invoke(count: int = 4, **changes: Any) -> dict[str, Any]:
        request = await store_request(**changes)
        for entry in LAPTOPS[:count]:
            await upload(sample(entry), entry["supplier_id"], request.id)
        graph = build_graph(persistence.checkpointer, persistence.store)
        state: dict[str, Any] = await graph.ainvoke(start_state(request), run_config())
        return state

    return invoke


async def test_profiles_and_ranking(run_laptops: Any, persistence: Persistence) -> None:
    namespace = ns("supplier-notes", 2)
    await persistence.store.aput(namespace, "earlier-run", {"text": "delivered early\x1b[31m"})
    try:
        state = await run_laptops()
    finally:
        await persistence.store.adelete(namespace, "earlier-run")

    profiles = {profile.supplier_id: profile for profile in state["supplier_profiles"]}
    assert list(profiles) == [1, 2, 3, 4]
    assert profiles[2].memory_citations == ["memory:supplier-notes/2/earlier-run"]
    assert profiles[2].memory_notes == ["delivered early"]
    assert profiles[1].memory_citations == []
    for profile in profiles.values():
        assert profile.data_gaps == []
        assert profile.recent_po_count is not None
        assert profile.recent_po_count > 0
        assert profile.delivery_estimate_days is not None
        assert profile.history_citations
    assert all("zentavo-compute" in citation for citation in profiles[1].history_citations)
    result = state["task_results"]["t3"]
    assert (result.ok, result.warnings) == (True, [])
    assert "memory:supplier-notes/2/earlier-run" in result.citations

    rows = state["comparison"].rows
    assert [row.supplier_id for row in rows] == [1, 2, 3, 4]
    assert [row.score for row in rows] == sorted((row.score for row in rows), reverse=True)
    assert rows[0].comparable_total_inr == 989430.0
    assert all(row.within_budget and row.rationale for row in rows)
    assert rows[3].warnings[0].startswith("subtotal_mismatch")
    assert state["comparison"].weights == {"price": 0.5, "delivery": 0.25, "performance": 0.25}


async def test_budget_puts_the_affordable_quotation_first(run_laptops: Any) -> None:
    rows = (await run_laptops(budget_inr=950000.0))["comparison"].rows
    assert [(row.supplier_id, row.within_budget) for row in rows] == [
        (4, True),
        (1, False),
        (2, False),
        (3, False),
    ]


async def test_only_suppliers_with_a_quotation_are_profiled(run_laptops: Any) -> None:
    state = await run_laptops(count=2)
    assert [profile.supplier_id for profile in state["supplier_profiles"]] == [1, 2]


@pytest.mark.parametrize("mcp_servers", ["/delivery-estimates:503"], indirect=True)
async def test_portal_failure_is_a_data_gap(run_laptops: Any) -> None:
    state = await run_laptops(count=1)
    [profile] = state["supplier_profiles"]
    assert profile.data_gaps == ["delivery_estimate"]
    assert profile.delivery_estimate_days is None
    result = state["task_results"]["t3"]
    assert result.ok
    assert result.warnings == [
        "supplier:1:delivery_estimate_unavailable:upstream_http",
        "attempts=3",
    ]
    assert state["comparison"].rows


async def test_erp_failure_leaves_the_other_sources(run_laptops: Any, mcp_servers: Servers) -> None:
    await mcp_servers.stop("erp-sql")
    state = await run_laptops(count=1)
    [profile] = state["supplier_profiles"]
    assert profile.data_gaps == ["performance", "recent_pos"]
    assert profile.delivery_estimate_days == 10
    assert state["comparison"].rows[0].performance_score == 0.5


async def test_newest_note_is_never_crowded_out(run_laptops: Any, persistence: Persistence) -> None:
    namespace = ns("supplier-notes", 2)
    for number in range(4):
        note = {"text": f"laptops for the new team, delivery {number}"}
        await persistence.store.aput(namespace, f"similar-{number}", note)
    await persistence.store.aput(namespace, "newest", {"text": "office moved"})
    state = await run_laptops()
    [profile] = [entry for entry in state["supplier_profiles"] if entry.supplier_id == 2]
    assert len(profile.memory_notes) == 3
    assert profile.memory_citations[0] == "memory:supplier-notes/2/newest"
