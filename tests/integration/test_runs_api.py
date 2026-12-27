import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from api_client import SMALL_ORDER, submit_request, wait_for_run
from servers import Servers

from procurement.api.main import create_app
from procurement.orchestration import graph
from procurement.orchestration.state import WorkerTaskState
from samples import CHAIRS, LAPTOPS

Auth = Callable[[str], dict[str, str]]


async def read_timeline(
    api: httpx.AsyncClient, headers: dict[str, str], run_id: str, limit: int
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    after: int | None = 0
    while after is not None:
        params = {"after_seq": after, "limit": limit}
        page = await api.get(f"/runs/{run_id}/timeline", params=params, headers=headers)
        assert page.status_code == 200, page.text
        assert len(page.json()["items"]) <= limit
        events += page.json()["items"]
        after = page.json()["next_after_seq"]
    return events


async def test_submitted_request_reaches_approval(
    no_cached_extractions: None, mcp_servers: Servers, api: httpx.AsyncClient, auth: Auth
) -> None:
    headers = auth("requester")
    run_id = await submit_request(api, headers, LAPTOPS)
    run = await wait_for_run(api, headers, run_id, "awaiting_approval", "failed")
    assert (run["status"], run["error"], run["finished_at"]) == ("awaiting_approval", None, None)
    assert run["current_node"] == "approval_gate"
    assert run["events_dropped"] == 0
    assert run["usage"]["llm_calls"] > 0
    assert run["usage"]["wall_time_s"] > 0
    assert run["usage"]["request_kind"] == "first"
    assert "extraction_cost_usd" in run["usage"]

    # The status is stored just before the last events of the stream.
    async with asyncio.timeout(10):
        while True:
            events = await read_timeline(api, headers, run_id, limit=7)
            if events[-1]["event_type"] == "interrupted":
                break
            await asyncio.sleep(0.05)
    assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
    started: dict[str, int] = {}
    for event in events:
        if event["event_type"] == "node_started":
            started.setdefault(event["node"], event["seq"])
    assert started["intake"] < started["planner"] < started["router"] < started["extraction"]
    assert max(started["extraction"], started["inventory"]) < started["supplier_intel"]
    assert started["supplier_intel"] < started["pricing"] < started["policy_check"]
    called = {e["payload"]["tool"] for e in events if e["event_type"] == "tool_called"}
    assert {"extract_quotation", "get_delivery_estimate"} <= called
    models = {event["node"] for event in events if event["event_type"] == "llm_call"}
    assert {"intake", "planner", "extraction", "policy_check", "recommend"} <= models


async def test_only_the_requester_and_approvers_see_a_run(
    mcp_servers: Servers, api: httpx.AsyncClient, auth: Auth
) -> None:
    owner, stranger = auth("approver"), auth("requester")
    run_id = await submit_request(api, owner, LAPTOPS[:1])
    run = await wait_for_run(api, owner, run_id, "awaiting_approval")
    listing = {"request_id": run["request_id"]}
    for url in (f"/runs/{run_id}", f"/runs/{run_id}/timeline"):
        assert (await api.get(url, headers=stranger)).status_code == 404
        assert (await api.get(url, headers=auth("admin"))).status_code == 200
        assert (await api.get(url)).status_code == 401
    assert (await api.get("/runs", params=listing, headers=stranger)).status_code == 404
    listed = (await api.get("/runs", params=listing, headers=auth("approver2"))).json()
    assert [(row["id"], row["status"]) for row in listed] == [(run_id, "awaiting_approval")]
    assert (await api.get(f"/runs/{uuid4()}", headers=owner)).status_code == 404


async def test_failed_run_shows_the_reason(
    mcp_servers: Servers, api: httpx.AsyncClient, auth: Auth
) -> None:
    await mcp_servers.stop("documents")
    headers = auth("requester")
    run_id = await submit_request(api, headers, LAPTOPS[:1])
    run = await wait_for_run(api, headers, run_id, "failed", "awaiting_approval")
    assert (run["status"], run["error"]) == ("failed", "extraction:transport")
    assert (run["current_node"], run["finished_at"] is None) == (None, False)


async def test_restarted_application_finishes_the_run(
    mcp_servers: Servers,
    quotation_store: Path,
    no_unfinished_runs: None,
    auth: Auth,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers, entered = auth("requester"), asyncio.Event()

    async def hang(state: WorkerTaskState) -> dict[str, Any]:
        entered.set()
        await asyncio.Event().wait()
        return {}

    def client(app: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    with monkeypatch.context() as patch:
        patch.setitem(graph.WORKERS, "pricing", hang)
        stopped = create_app()
        async with stopped.router.lifespan_context(stopped), client(stopped) as api:
            run_id = await submit_request(api, headers, CHAIRS, **SMALL_ORDER)
            async with asyncio.timeout(20):
                await entered.wait()

    restarted = create_app()
    async with restarted.router.lifespan_context(restarted), client(restarted) as api:
        run = await wait_for_run(api, headers, run_id, "completed", "failed")
        assert (run["status"], run["error"]) == ("completed", None)
        events = await read_timeline(api, headers, run_id, limit=500)
    starts = [e["node"] for e in events if e["event_type"] == "node_started"]
    assert (starts.count("extraction"), starts.count("pricing")) == (1, 2)
    assert [e["event_type"] for e in events].count("resumed") == 1
