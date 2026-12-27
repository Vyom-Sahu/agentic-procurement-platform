import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from conftest import superuser_dsn
from runner_harness import Harness
from servers import Servers
from sqlalchemy.ext.asyncio import AsyncSession

from procurement.config import get_settings
from procurement.db.models import RunEvent
from procurement.orchestration.events import MAX_PAYLOAD_BYTES, RunEventObserver
from procurement.orchestration.runner import RunBusy
from procurement.orchestration.usage import RunUsage, summarize_usage
from procurement.schemas.domain import ApprovalDecision
from samples import LAPTOPS, sample

PendingRun = Callable[..., Awaitable[UUID]]
APPROVE = ApprovalDecision(decision="approve")


@pytest.fixture
async def laptop_run(
    database: str, pending_run: PendingRun, store_request: Any, upload: Any
) -> Callable[..., Awaitable[UUID]]:
    connection = await asyncpg.connect(superuser_dsn(database))
    await connection.execute("DELETE FROM erp.quotation_extracts")
    await connection.close()

    async def create(count: int = 2) -> UUID:
        request = await store_request()
        for entry in LAPTOPS[:count]:
            await upload(sample(entry), entry["supplier_id"], request.id)
        return await pending_run(request)

    return create


def of_type(events: list[RunEvent], event_type: str) -> list[RunEvent]:
    return [event for event in events if event.event_type == event_type]


async def usage_of_run(harness: Harness, run_id: UUID) -> RunUsage:
    async with AsyncSession(harness.engine) as session:
        return await summarize_usage(session, run_id, get_settings())


@pytest.mark.parametrize("mcp_servers", ["/delivery-estimates:503"], indirect=True)
async def test_timeline_of_a_run_with_a_failing_portal(
    harness: Harness, laptop_run: Any, mcp_servers: Servers
) -> None:
    run_id = await laptop_run(count=1)
    async with harness.recording_runner() as runner:
        await runner.execute_run(run_id)
    events = await harness.events(run_id)
    assert [event.seq for event in events] == list(range(1, len(events) + 1))
    assert (events[0].event_type, events[0].payload) == ("status_changed", {"status": "running"})

    started = of_type(events, "node_started")
    finished = of_type(events, "node_finished")
    nodes = {event.node for event in started}
    assert nodes >= {"intake", "planner", "router", "extraction", "supplier_intel", "recommend"}
    for node in {event.node for event in finished}:
        first_start = next(event.seq for event in started if event.node == node)
        assert first_start < next(event.seq for event in finished if event.node == node)
    assert all(event.payload["duration_ms"] >= 0 for event in finished)
    steps = {event.node: event.payload["langgraph_step"] for event in started}
    assert steps["extraction"] == steps["inventory"] < steps["supplier_intel"] < steps["pricing"]

    calls = of_type(events, "tool_called")
    estimates = [e.payload for e in calls if e.payload["tool"] == "get_delivery_estimate"]
    assert [(call["attempt"], call["ok"], call["error_type"]) for call in estimates] == [
        (1, False, "upstream_http"),
        (2, False, "upstream_http"),
        (3, False, "upstream_http"),
    ]
    extractions = [e.payload for e in calls if e.payload["tool"] == "extract_quotation"]
    assert [(call["attempt"], call["ok"]) for call in extractions] == [(1, True)]
    assert {event.node for event in calls} == {"extraction", "inventory", "supplier_intel"}


async def test_numbering_continues_over_a_pause(harness: Harness, pending_run: PendingRun) -> None:
    from pause_graph import build_pause_graph

    run_id = await pending_run()
    async with harness.recording_runner(build_pause_graph(harness.persistence.checkpointer)) as r:
        pausing = asyncio.create_task(r.execute_run(run_id))
        await harness.wait_for(run_id, "awaiting_approval")
        # The pausing stream may still be writing its last events.
        await r.resume_run(run_id, APPROVE)
        await pausing
        with pytest.raises(RunBusy):
            await r.resume_run(run_id, APPROVE)
    events = await harness.events(run_id)
    assert [event.seq for event in events] == list(range(1, len(events) + 1))
    types = [event.event_type for event in events]
    assert types.count("interrupted") == 1
    assert types.count("resumed") == 1
    assert types.index("interrupted") < types.index("resumed")
    assert events[-1].payload == {"status": "completed"}
    assert not any((event.node or "").startswith("__") for event in events)


async def test_usage_of_first_and_repeated_requests(
    harness: Harness, laptop_run: Any, mcp_servers: Servers
) -> None:
    first, repeat = await laptop_run(), await laptop_run()
    async with harness.recording_runner() as runner:
        await runner.execute_run(first)
        await runner.execute_run(repeat)
    calls = [event.payload for event in of_type(await harness.events(first), "llm_call")]
    by_node = {event.node for event in of_type(await harness.events(first), "llm_call")}
    assert by_node >= {"intake", "planner", "extraction", "inventory", "pricing"}
    graph_calls = [call for call in calls if call["source"] == "graph"]
    assert all(call["input_tokens"] > 0 and call["output_tokens"] > 0 for call in graph_calls)
    assert {call["model"] for call in graph_calls} == {"fake-fast", "fake-reasoning"}
    assert {call["provider"] for call in calls} == {"fake"}
    assert [call["cache_hit"] for call in calls if call["source"] == "mcp:documents"] == [False] * 2

    usage = await usage_of_run(harness, first)
    assert usage.input_tokens == sum(call["input_tokens"] for call in calls)
    assert usage.output_tokens == sum(call["output_tokens"] for call in calls)
    assert (usage.request_kind, usage.extraction_cache_misses) == ("first", 2)
    assert usage.estimated_cost_usd is None
    assert usage.wall_time_s is not None

    usage = await usage_of_run(harness, repeat)
    assert (usage.request_kind, usage.extraction_cache_hits) == ("repeat", 2)


async def test_lost_event_is_counted_and_logged(
    harness: Harness,
    pending_run: PendingRun,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    run_id = await pending_run()
    original = RunEventObserver._write
    attempts = 0

    async def failing(self: RunEventObserver, event: Any) -> None:
        nonlocal attempts
        if event.seq == 2:
            attempts += 1
            raise OSError("disk full")
        await original(self, event)

    monkeypatch.setattr(RunEventObserver, "_write", failing)
    observer = await RunEventObserver.open(harness.engine, run_id)
    for number in range(3):
        observer.emit("test", None, {"number": number})
    with caplog.at_level(logging.ERROR):
        await observer.aclose()
    assert attempts == 2
    assert [event.seq for event in await harness.events(run_id)] == [1, 3]
    assert (await harness.run(run_id)).events_dropped == 1
    assert f"run {run_id}: lost event test" in caplog.text


async def test_payloads_are_cleaned_and_capped(harness: Harness, pending_run: PendingRun) -> None:
    run_id = await pending_run()
    observer = await RunEventObserver.open(harness.engine, run_id)
    observer.emit("test", None, {"text": "a\x1b[31m\x00b"})
    observer.emit("test", None, {"text": "x" * MAX_PAYLOAD_BYTES})
    await observer.aclose()
    small, large = await harness.events(run_id)
    assert small.payload == {"text": "ab"}
    assert large.payload["truncated"] is True
