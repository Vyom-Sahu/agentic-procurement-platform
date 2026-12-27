import asyncio
from collections.abc import Callable
from typing import Any

import httpx
from api_client import submit_request, wait_for_run
from conftest import user_id
from servers import Servers

from samples import LAPTOPS

Auth = Callable[[str], dict[str, str]]
APPROVE = {"decision": "approve"}
REJECT = {"decision": "reject", "comment": "not now"}


async def paused_run(api: httpx.AsyncClient, headers: dict[str, str]) -> tuple[str, str]:
    """A run that waits for approval, and the id of its approval."""
    run_id = await submit_request(api, headers, LAPTOPS[:2])
    run = await wait_for_run(api, headers, run_id, "awaiting_approval", "failed")
    assert run["status"] == "awaiting_approval", run["error"]
    return run_id, run["approval_id"]


async def queue(api: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, dict[str, Any]]:
    response = await api.get("/approvals", params={"status": "open"}, headers=headers)
    assert response.status_code == 200, response.text
    return {entry["id"]: entry for entry in response.json()}


async def test_approver_cannot_decide_their_own_request(
    mcp_servers: Servers, api: httpx.AsyncClient, auth: Auth
) -> None:
    owner, colleague = auth("approver"), auth("approver2")
    run_id, approval_id = await paused_run(api, owner)
    url = f"/approvals/{approval_id}"
    assert approval_id not in await queue(api, owner)
    entry = (await queue(api, colleague))[approval_id]
    assert (entry["run_id"], entry["requester_id"]) == (run_id, str(user_id("approver")))
    assert (entry["budget_inr"], entry["over_budget"]) == (1200000.5, False)

    for decision in (APPROVE, REJECT):
        blocked = await api.post(f"{url}/decision", json=decision, headers=owner)
        assert (blocked.status_code, blocked.json()) == (
            403,
            {"detail": "approvers cannot decide their own requests"},
        )
    assert (await api.get(url, headers=owner)).json()["can_decide"] is False
    detail = (await api.get(url, headers=colleague)).json()
    assert (detail["can_decide"], detail["status"]) == (True, "open")
    assert detail["payload"]["policy"]["approval_required"] is True
    assert len(detail["payload"]["comparison"]["rows"]) == 2

    accepted = await api.post(f"{url}/decision", json=APPROVE, headers=colleague)
    assert accepted.status_code == 202
    assert accepted.json()["approval_status"] == "approved"
    run = await wait_for_run(api, owner, run_id, "completed", "failed")
    assert run["error"] is None
    again = await api.post(f"{url}/decision", json=REJECT, headers=colleague)
    assert again.status_code == 409
    decided = (await api.get(url, headers=colleague)).json()
    assert (decided["status"], decided["decided_by"]) == ("approved", str(user_id("approver2")))
    assert approval_id not in await queue(api, colleague)

    params = {"event_type": "approval_decided", "chain_id": "api"}
    audit = (await api.get("/admin/audit", params=params, headers=auth("admin"))).json()["items"]
    [record] = [row for row in audit if row["resource"] == approval_id]
    assert record["actor_id"] == str(user_id("approver2"))
    assert record["details"] == {"decision": "approve", "run_id": run_id}


async def test_admin_cannot_decide_their_own_request(
    mcp_servers: Servers, api: httpx.AsyncClient, auth: Auth
) -> None:
    _, approval_id = await paused_run(api, auth("admin"))
    url = f"/approvals/{approval_id}/decision"
    for decision in (APPROVE, REJECT):
        assert (await api.post(url, json=decision, headers=auth("admin"))).status_code == 403
    assert approval_id not in await queue(api, auth("admin"))


async def test_requesters_only_look(
    mcp_servers: Servers, api: httpx.AsyncClient, auth: Auth
) -> None:
    requester = auth("requester")
    _, approval_id = await paused_run(api, requester)
    url = f"/approvals/{approval_id}"
    assert (await api.get("/approvals", headers=requester)).status_code == 403
    assert (await api.post(f"{url}/decision", json=APPROVE, headers=requester)).status_code == 403
    assert (await api.get(url, headers=requester)).json()["can_decide"] is False

    _, foreign = await paused_run(api, auth("approver"))
    assert (await api.get(f"/approvals/{foreign}", headers=requester)).status_code == 404


async def test_one_of_two_simultaneous_decisions_wins(
    mcp_servers: Servers, api: httpx.AsyncClient, auth: Auth
) -> None:
    run_id, approval_id = await paused_run(api, auth("requester"))
    url = f"/approvals/{approval_id}/decision"
    silent = await api.post(url, json={"decision": "reject"}, headers=auth("approver"))
    assert silent.status_code == 422
    responses = await asyncio.gather(
        api.post(url, json=REJECT, headers=auth("approver")),
        api.post(url, json=REJECT, headers=auth("approver2")),
    )
    assert sorted(response.status_code for response in responses) == [202, 409]
    run = await wait_for_run(api, auth("requester"), run_id, "completed", "failed")
    assert run["error"] is None
