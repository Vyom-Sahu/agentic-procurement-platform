"""One request through the running stack, from upload to purchase order. Exit 0 when it works."""

import sys

import httpx
from demo_client import DemoFailure, User, expect_intact_audit, expect_order

from procurement.config import get_settings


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
    approver.decide(approval["id"])
    run = requester.wait_for_run(run_id, "completed")
    print(f"approved: {approval['summary']}")

    lines = expect_order(run_id)
    print(f"order PO-{run_id} with {lines} lines, {run['usage']['llm_calls']} model calls")

    print(f"audit chains intact: {', '.join(expect_intact_audit(User(base_url, 'admin')))}")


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
