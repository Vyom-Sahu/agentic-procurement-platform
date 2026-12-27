import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from conftest import superuser_dsn, user_id
from langgraph.graph import END, START, StateGraph
from pause_graph import PauseState, build_pause_graph
from runner_harness import Harness
from servers import Servers
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from procurement.db.models import Approval, ProcurementDecisionRecord, Run
from procurement.orchestration.recovery import RecoveryReport, reconcile_orphans
from procurement.orchestration.runner import AnyGraph, RunBusy, Runner
from procurement.schemas.domain import ApprovalDecision
from samples import LAPTOPS, sample

PendingRun = Callable[..., Awaitable[UUID]]
pytestmark = pytest.mark.usefixtures("no_unfinished_runs")


class Dispatched:
    """Runs dispatched work as tasks and collects the outcomes."""

    def __init__(self, runner: Runner) -> None:
        self._runner = runner
        self._tasks: list[asyncio.Task[None]] = []

    def dispatch_execute(self, run_id: UUID) -> None:
        self._tasks.append(asyncio.create_task(self._runner.execute_run(run_id)))

    def dispatch_resume(self, run_id: UUID, decision: ApprovalDecision) -> None:
        self._tasks.append(asyncio.create_task(self._runner.resume_run(run_id, decision)))

    def dispatch_resume_in_place(self, run_id: UUID) -> None:
        self._tasks.append(asyncio.create_task(self._runner.resume_in_place(run_id)))

    async def outcomes(self) -> list[Any]:
        return await asyncio.gather(*self._tasks, return_exceptions=True)


def slow_graph(harness: Harness, entered: asyncio.Event, visits: list[str]) -> AnyGraph:
    """first -> slow -> END, where slow hangs on its first visit only."""

    def first(state: PauseState) -> dict[str, str]:
        visits.append("first")
        return {"visited": "first"}

    async def slow(state: PauseState) -> dict[str, str]:
        visits.append("slow")
        if visits.count("slow") == 1:
            entered.set()
            await asyncio.Event().wait()
        await asyncio.sleep(0.1)
        return {"visited": "slow"}

    builder = StateGraph(PauseState)
    builder.add_node("first", first)
    builder.add_node("slow", slow)
    builder.add_edge(START, "first")
    builder.add_edge("first", "slow")
    builder.add_edge("slow", END)
    return builder.compile(checkpointer=harness.persistence.checkpointer)


async def crash_in_slow_node(runner: Runner, run_id: UUID, entered: asyncio.Event) -> None:
    task = asyncio.create_task(runner.execute_run(run_id))
    async with asyncio.timeout(10):
        await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_crashed_run_continues_from_its_checkpoint(
    harness: Harness, pending_run: PendingRun
) -> None:
    run_id, entered, visits = await pending_run(), asyncio.Event(), list[str]()
    async with harness.runner(slow_graph(harness, entered, visits)) as runner:
        await crash_in_slow_node(runner, run_id, entered)
        assert (await harness.run(run_id)).status == "running"
        assert await harness.locks(run_id) == 0

        dispatched = Dispatched(runner)
        report = await reconcile_orphans(harness.engine, dispatched)
        assert report == RecoveryReport(resumed_in_place=[run_id])
        assert await dispatched.outcomes() == [None]
    assert (await harness.run(run_id)).status == "completed"
    assert visits == ["first", "slow", "slow"]


async def test_two_recoveries_start_one_stream(harness: Harness, pending_run: PendingRun) -> None:
    run_id, entered, visits = await pending_run(), asyncio.Event(), list[str]()
    async with harness.runner(slow_graph(harness, entered, visits)) as runner:
        await crash_in_slow_node(runner, run_id, entered)
        dispatched = Dispatched(runner)
        await asyncio.gather(
            reconcile_orphans(harness.engine, dispatched),
            reconcile_orphans(harness.engine, dispatched),
        )
        outcomes = await dispatched.outcomes()
    assert [type(outcome) for outcome in outcomes if outcome is not None] in ([RunBusy], [])
    assert visits.count("slow") == 2
    assert (await harness.run(run_id)).status == "completed"


async def test_run_that_died_before_its_first_checkpoint(
    harness: Harness, pending_run: PendingRun
) -> None:
    run_id = await pending_run()
    async with AsyncSession(harness.engine) as session, session.begin():
        await session.execute(update(Run).where(Run.id == run_id).values(status="running"))
    async with harness.runner() as runner:
        dispatched = Dispatched(runner)
        await reconcile_orphans(harness.engine, dispatched)
        assert await dispatched.outcomes() == [None]
    assert (await harness.run(run_id)).status == "awaiting_approval"


async def test_pending_run_is_executed(harness: Harness, pending_run: PendingRun) -> None:
    run_id = await pending_run()
    async with harness.runner() as runner:
        dispatched = Dispatched(runner)
        report = await reconcile_orphans(harness.engine, dispatched)
        assert report == RecoveryReport(executed=[run_id])
        await dispatched.outcomes()
        # Now it waits for a decision that nobody has made: there is nothing to recover.
        assert await reconcile_orphans(harness.engine, dispatched) == RecoveryReport()
    assert (await harness.run(run_id)).status == "awaiting_approval"


async def approve(harness: Harness, run_id: UUID, status: str) -> None:
    """Store a decision the way the API does, without continuing the run."""
    async with AsyncSession(harness.engine) as session, session.begin():
        await session.execute(
            update(Approval)
            .where(Approval.run_id == run_id)
            .values(status="approved", decided_by=user_id("approver"), decided_at=func.now())
        )
        await session.execute(update(Run).where(Run.id == run_id).values(status=status))


async def test_stored_decision_is_delivered(
    harness: Harness, mcp_servers: Servers, pending_run: PendingRun, store_request: Any, upload: Any
) -> None:
    request = await store_request()
    await upload(sample(LAPTOPS[0]), 1, request.id)
    run_id = await pending_run(request)
    async with harness.runner(harness.real_graph()) as runner:
        await runner.execute_run(run_id)
        await approve(harness, run_id, "awaiting_approval")
        dispatched = Dispatched(runner)
        report = await reconcile_orphans(harness.engine, dispatched)
        assert report == RecoveryReport(decisions_delivered=[run_id])
        assert await dispatched.outcomes() == [None]
    assert (await harness.run(run_id)).status == "completed"
    async with AsyncSession(harness.engine) as session:
        query = select(func.count()).where(ProcurementDecisionRecord.run_id == run_id)
        assert await session.scalar(query) == 1


async def test_decision_taken_over_but_not_yet_applied(
    harness: Harness, pending_run: PendingRun
) -> None:
    """The process died after marking the run as running, before the graph saw the decision."""
    run_id = await pending_run()
    async with harness.runner(build_pause_graph(harness.persistence.checkpointer)) as runner:
        await runner.execute_run(run_id)
        await approve(harness, run_id, "running")
        dispatched = Dispatched(runner)
        await reconcile_orphans(harness.engine, dispatched)
        assert await dispatched.outcomes() == [None]
    assert (await harness.run(run_id)).status == "completed"


async def test_run_driven_elsewhere_is_left_alone(
    harness: Harness, pending_run: PendingRun, database: str
) -> None:
    run_id = await pending_run()
    async with AsyncSession(harness.engine) as session, session.begin():
        await session.execute(update(Run).where(Run.id == run_id).values(status="running"))
    other = await asyncpg.connect(superuser_dsn(database))
    try:
        await other.execute("SELECT pg_advisory_lock(2, hashtext($1))", str(run_id))
        async with harness.runner() as runner:
            assert await reconcile_orphans(harness.engine, Dispatched(runner)) == RecoveryReport()
    finally:
        await other.close()
    assert (await harness.run(run_id)).status == "running"


async def test_lock_probe_matches_only_run_locks(harness: Harness, pending_run: PendingRun) -> None:
    run_id = await pending_run()
    async with harness.engine.connect() as connection, harness.runner() as runner:
        # The audit service locks with class 1 and may hash to the same key.
        await connection.execute(
            text("SELECT pg_advisory_xact_lock(1, hashtext(:id))"), {"id": str(run_id)}
        )
        dispatched = Dispatched(runner)
        report = await reconcile_orphans(harness.engine, dispatched)
        await dispatched.outcomes()
    assert report.executed == [run_id]
