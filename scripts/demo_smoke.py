"""One request through the running stack, from upload to purchase order. Exit 0 when it works."""

import asyncio
import sys

import asyncpg
import httpx
from demo_client import DemoFailure, User, expect

from procurement.config import get_settings


async def stored_outcome(run_id: str) -> tuple[str | None, int]:
    """The order id of the stored decision, and the number of order lines in the ERP."""
    connection = await asyncpg.connect(get_settings().dsn("app"))
    try:
        order_id = await connection.fetchval(
            "SELECT po_id FROM app.procurement_decisions WHERE run_id = $1", run_id
        )
        lines = await connection.fetchval(
            "SELECT count(*) FROM erp.purchase_orders WHERE run_id = $1", run_id
        )
    finally:
        await connection.close()
    return order_id, lines


def smoke() -> None:
    base_url = get_settings().api_base_url
    requester = User(base_url, "requester")
    run_id = requester.submit_request(
        "laptops", title="Smoke test laptops", budget_inr=1_200_000, scenario="demo"
    )
    requester.wait_for_run(run_id, "awaiting_approval")
    print(f"run {run_id} waits for approval")

    approver = User(base_url, "approver")
    approval = approver.open_approval(run_id)
    if approval is None:
        raise DemoFailure("the approval is not in the approver's queue")
    approver.call("POST", f"/approvals/{approval['id']}/decision", json={"decision": "approve"})
    run = requester.wait_for_run(run_id, "completed")
    print(f"approved: {approval['summary']}")

    order_id, lines = asyncio.run(stored_outcome(run_id))
    expect(order_id == f"PO-{run_id}", f"unexpected order in the decision: {order_id}")
    expect(lines > 0, "the ERP has no purchase order lines")
    print(f"order {order_id} with {lines} lines, {run['usage']['llm_calls']} model calls")

    chains = User(base_url, "admin").call("GET", "/admin/audit/verify")
    broken = [name for name, chain in chains.items() if not chain["ok"]]
    expect(not broken, f"broken audit chains: {broken}")
    print(f"audit chains intact: {', '.join(sorted(chains))}")


def main() -> int:
    try:
        smoke()
    except (DemoFailure, httpx.HTTPError, OSError) as error:
        print(f"smoke test failed: {error}", file=sys.stderr)
        return 1
    print("smoke test passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
