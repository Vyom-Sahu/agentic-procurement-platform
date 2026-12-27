from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

import pytest
from runner_harness import Harness
from seed_erp import CHAIR_SKU
from servers import Servers

from procurement.evals.trajectory import check_trajectory, expected_waves
from procurement.schemas.domain import ApprovalDecision
from samples import CHAIRS, LAPTOPS, sample

CHAIR_REQUEST = {
    "category": "office-chairs",
    "sku": CHAIR_SKU,
    "quantity": 20,
    "budget_inr": 240000.0,
}


@pytest.fixture
def run_scenario(
    harness: Harness,
    mcp_servers: Servers,
    pending_run: Callable[..., Awaitable[UUID]],
    store_request: Any,
    upload: Any,
) -> Callable[..., Awaitable[list[dict[str, Any]]]]:
    """Run a scenario to its approval, and past it when approved; return the timeline."""

    async def run(
        scenario: str, entries: list[dict[str, Any]], *, approve: bool = False, **changes: Any
    ) -> list[dict[str, Any]]:
        request = await store_request(scenario=scenario, **changes)
        for entry in entries:
            await upload(sample(entry), entry["supplier_id"], request.id)
        run_id = await pending_run(request)
        async with harness.recording_runner() as runner:
            await runner.execute_run(run_id)
            assert (await harness.run(run_id)).status == "awaiting_approval"
            if approve:
                await runner.resume_run(run_id, ApprovalDecision(decision="approve"))
        return [
            {name: getattr(event, name) for name in ("seq", "node", "event_type", "payload")}
            for event in await harness.events(run_id)
        ]

    return run


async def test_demo(run_scenario: Any) -> None:
    events = await run_scenario("demo", LAPTOPS, approve=True)
    result = check_trajectory(events, expected_waves("demo"))
    assert result.ok, result
    assert result.actual[-1] == ["finalize"]

    # The check must be able to fail.
    reordered = expected_waves("demo")
    reordered[2], reordered[3] = reordered[3], reordered[2]
    assert check_trajectory(events, reordered).first_mismatch == 2


@pytest.mark.parametrize("mcp_servers", ["/delivery-estimates:503"], indirect=True)
async def test_portal_down(run_scenario: Any) -> None:
    result = check_trajectory(
        await run_scenario("portal-down", LAPTOPS), expected_waves("portal-down")
    )
    assert result.ok, result


async def test_over_budget(run_scenario: Any) -> None:
    events = await run_scenario("over-budget", CHAIRS, **CHAIR_REQUEST)
    result = check_trajectory(events, expected_waves("over-budget"))
    assert result.ok, result
