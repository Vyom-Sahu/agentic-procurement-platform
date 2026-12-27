import asyncio
import json
import logging
import shutil
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from langchain_core.callbacks import AsyncCallbackHandler, BaseCallbackHandler
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from pause_graph import PauseState, build_pause_graph
from servers import Servers
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from procurement.audit.service import AuditService
from procurement.config import get_settings
from procurement.db.models import Approval, AuditLog, Run
from procurement.llm import fake
from procurement.orchestration.graph import build_graph
from procurement.orchestration.persistence import Persistence
from procurement.orchestration.runner import AnyGraph, NoopObserver, RunBusy, Runner
from procurement.schemas.domain import ApprovalDecision, PurchaseRequestView
from samples import LAPTOPS, sample, unknown_pdf

PendingRun = Callable[..., Awaitable[UUID]]
Upload = Callable[..., Awaitable[str]]
StoreRequest = Callable[..., Awaitable[PurchaseRequestView]]
APPROVE = ApprovalDecision(decision="approve")
LOCKS = text(
    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = 2 "
    "AND objid = CAST(hashtext(:run_id) AS oid) AND granted"
)


class Harness:
    """Builds runners over one database and reads what they store."""

    def __init__(self, engine: AsyncEngine, audit: AuditService, persistence: Persistence) -> None:
        self.engine, self.audit, self.persistence = engine, audit, persistence

    @asynccontextmanager
    async def runner(
        self, graph: AnyGraph | None = None, observer: NoopObserver | None = None
    ) -> AsyncIterator[Runner]:
        async def observe(run_id: UUID) -> NoopObserver:
            return observer or NoopObserver()

        chosen = graph or build_pause_graph(self.persistence.checkpointer)
        runner = Runner(get_settings(), self.engine, self.audit, lambda: chosen, observe)
        try:
            yield runner
        finally:
            await runner.close()

    async def run(self, run_id: UUID) -> Run:
        async with AsyncSession(self.engine) as session:
            return await session.get_one(Run, run_id)

    async def wait_for(self, run_id: UUID, status: str) -> None:
        async with asyncio.timeout(10):
            while (await self.run(run_id)).status != status:
                await asyncio.sleep(0.01)

    async def approvals(self, run_id: UUID) -> list[Approval]:
        async with AsyncSession(self.engine) as session:
            query = select(Approval).where(Approval.run_id == run_id)
            return list(await session.scalars(query))

    async def locks(self, run_id: UUID) -> int:
        async with self.engine.connect() as connection:
            return await connection.scalar(LOCKS, {"run_id": str(run_id)}) or 0


@pytest.fixture
def harness(app_engine: AsyncEngine, audit: AuditService, persistence: Persistence) -> Harness:
    return Harness(app_engine, audit, persistence)


class Gate:
    """A one-node graph that runs until it is opened."""

    def __init__(self) -> None:
        self.open = asyncio.Event()
        self.entered: list[int] = []

        async def node(state: PauseState) -> dict[str, str]:
            self.entered.append(1)
            await self.open.wait()
            return {"visited": "node"}

        builder = StateGraph(PauseState)
        builder.add_node("node", node)
        builder.add_edge(START, "node")
        builder.add_edge("node", END)
        self.graph: AnyGraph = builder.compile(checkpointer=InMemorySaver())

    async def wait_entered(self, count: int = 1) -> None:
        async with asyncio.timeout(10):
            while len(self.entered) < count:
                await asyncio.sleep(0.01)


async def test_pause_resume_complete(harness: Harness, pending_run: PendingRun) -> None:
    run_id = await pending_run()
    async with harness.runner() as runner:
        await runner.execute_run(run_id)
        paused = await harness.run(run_id)
        assert (paused.status, paused.finished_at) == ("awaiting_approval", None)
        [approval] = await harness.approvals(run_id)
        assert (approval.status, approval.payload) == ("open", {"q": "approve?"})

        await runner.resume_run(run_id, APPROVE)
    done = await harness.run(run_id)
    assert (done.status, done.error) == ("completed", None)
    assert done.finished_at is not None
    assert done.started_at == paused.started_at
    async with AsyncSession(harness.engine) as session:
        query = select(AuditLog.event_type).where(AuditLog.resource == str(run_id))
        events = (await session.scalars(query.order_by(AuditLog.chain_seq))).all()
    assert events == ["run_awaiting_approval", "run_completed"]


async def test_replayed_pause_keeps_one_approval(harness: Harness, pending_run: PendingRun) -> None:
    run_id = await pending_run()
    async with harness.runner() as runner:
        await runner.execute_run(run_id)
        async with AsyncSession(harness.engine) as session, session.begin():
            await session.execute(update(Run).where(Run.id == run_id).values(status="running"))
        await runner.resume_in_place(run_id)
    assert (await harness.run(run_id)).status == "awaiting_approval"
    assert len(await harness.approvals(run_id)) == 1


async def test_second_execution_is_busy_and_locks_do_not_leak(
    harness: Harness, pending_run: PendingRun, caplog: pytest.LogCaptureFixture
) -> None:
    run_id, gate = await pending_run(), Gate()
    async with harness.runner(gate.graph) as runner:
        first = asyncio.create_task(runner.execute_run(run_id))
        await gate.wait_entered()
        assert await harness.locks(run_id) == 1
        with caplog.at_level(logging.WARNING), pytest.raises(RunBusy, match="locked"):
            await runner.execute_run(run_id)
        assert "own a lock" not in caplog.text
        assert await harness.locks(run_id) == 1
        gate.open.set()
        await first
        assert await harness.locks(run_id) == 0
        with pytest.raises(RunBusy, match="not pending"):
            await runner.execute_run(run_id)
        assert await harness.locks(run_id) == 0
    assert len(gate.entered) == 1


async def test_only_one_of_two_resumes_proceeds(harness: Harness, pending_run: PendingRun) -> None:
    run_id = await pending_run()
    async with harness.runner() as runner:
        await runner.execute_run(run_id)
        results = await asyncio.gather(
            runner.resume_run(run_id, APPROVE),
            runner.resume_run(run_id, APPROVE),
            return_exceptions=True,
        )
    assert [type(result) for result in results if result] == [RunBusy]
    assert (await harness.run(run_id)).status == "completed"


async def test_runs_wait_for_a_free_slot(
    harness: Harness, pending_run: PendingRun, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAX_CONCURRENT_RUNS", "1")
    get_settings.cache_clear()
    first_id, second_id, gate = await pending_run(), await pending_run(), Gate()
    async with harness.runner(gate.graph) as runner:
        first = asyncio.create_task(runner.execute_run(first_id))
        await gate.wait_entered()
        second = asyncio.create_task(runner.execute_run(second_id))
        await asyncio.sleep(0.2)
        assert not second.done()
        assert (await harness.run(second_id)).status == "pending"
        gate.open.set()
        await asyncio.gather(first, second)
    for run_id in (first_id, second_id):
        assert (await harness.run(run_id)).status == "completed"


class SlowClose(NoopObserver):
    def __init__(self, seconds: float) -> None:
        self._seconds = seconds

    async def aclose(self) -> None:
        await asyncio.sleep(self._seconds)


async def test_decision_waits_for_the_pausing_stream(
    harness: Harness, pending_run: PendingRun, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id = await pending_run()
    async with harness.runner(observer=SlowClose(1.0)) as runner:
        pausing = asyncio.create_task(runner.execute_run(run_id))
        await harness.wait_for(run_id, "awaiting_approval")
        assert not pausing.done()
        await runner.resume_run(run_id, APPROVE)
        await pausing
    assert (await harness.run(run_id)).status == "completed"

    monkeypatch.setenv("RESUME_LOCK_WAIT_S", "0.3")
    get_settings.cache_clear()
    run_id = await pending_run()
    async with harness.runner(observer=SlowClose(1.5)) as runner:
        pausing = asyncio.create_task(runner.execute_run(run_id))
        await harness.wait_for(run_id, "awaiting_approval")
        with pytest.raises(RunBusy, match="locked"):
            await runner.resume_run(run_id, APPROVE)
        await pausing
    assert (await harness.run(run_id)).status == "awaiting_approval"


async def test_exception_fails_the_run(harness: Harness, pending_run: PendingRun) -> None:
    def explode(state: PauseState) -> PauseState:
        raise ZeroDivisionError

    builder = StateGraph(PauseState)
    builder.add_node("explode", explode)
    builder.add_edge(START, "explode")
    run_id = await pending_run()
    async with harness.runner(builder.compile()) as runner:
        await runner.execute_run(run_id)
    run = await harness.run(run_id)
    assert (run.status, run.error) == ("failed", "exception:ZeroDivisionError")
    assert run.finished_at is not None
    assert await harness.locks(run_id) == 0


async def test_recursion_limit_leaves_room_for_the_loop_guard(
    harness: Harness, pending_run: PendingRun
) -> None:
    limits: list[Any] = []
    async with harness.runner() as runner:
        original = runner.run_config

        def recording(*args: Any) -> Any:
            config = original(*args)
            limits.append(config["recursion_limit"])
            return config

        runner.run_config = recording  # type: ignore[method-assign]
        run_id = await pending_run()
        await runner.execute_run(run_id)
        async with AsyncSession(harness.engine) as session, session.begin():
            await session.execute(update(Run).where(Run.id == run_id).values(status="running"))
        await runner.resume_in_place(run_id)
        await runner.resume_run(run_id, APPROVE)
    assert limits == [2 * get_settings().max_plan_iterations + 10] * 3


async def test_documents_server_down_fails_the_run(
    harness: Harness, pending_run: PendingRun, mcp_servers: Servers
) -> None:
    await mcp_servers.stop("documents")
    run_id = await pending_run()
    graph = build_graph(harness.persistence.checkpointer, harness.persistence.store)
    async with harness.runner(graph) as runner:
        await runner.execute_run(run_id)
    run = await harness.run(run_id)
    assert (run.status, run.error) == ("failed", "extraction:transport")


async def test_unreadable_quotations_fail_the_run(
    harness: Harness,
    pending_run: PendingRun,
    mcp_servers: Servers,
    store_request: StoreRequest,
    upload: Upload,
) -> None:
    request = await store_request()
    await upload(unknown_pdf(), 1, request.id)
    run_id = await pending_run(request)
    graph = build_graph(harness.persistence.checkpointer, harness.persistence.store)
    async with harness.runner(graph) as runner:
        await runner.execute_run(run_id)
    run = await harness.run(run_id)
    assert (run.status, run.error) == ("failed", "extraction:no_quotes_extracted")


class PlannerCalls(AsyncCallbackHandler):
    def __init__(self) -> None:
        self.count: Counter[str] = Counter()

    async def on_chat_model_start(self, *args: Any, metadata: Any = None, **kwargs: Any) -> None:
        self.count[metadata["langgraph_node"]] += 1


async def test_erp_outage_and_model_fallback_do_not_fail_the_run(
    harness: Harness,
    pending_run: PendingRun,
    mcp_servers: Servers,
    store_request: StoreRequest,
    upload: Upload,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixtures = tmp_path / "llm"
    shutil.copytree(fake.FIXTURE_ROOT, fixtures)
    plan_file = fixtures / "planner" / "demo.json"
    plan = json.loads(plan_file.read_text())
    plan["responses"][0]["fail_transport"] = ["reasoning"]
    plan_file.write_text(json.dumps(plan))
    monkeypatch.setattr(fake, "FIXTURE_ROOT", fixtures)
    await mcp_servers.stop("erp-sql")

    calls = PlannerCalls()

    class Observer(NoopObserver):
        def callbacks(self) -> list[BaseCallbackHandler]:
            return [calls]

    request = await store_request()
    await upload(sample(LAPTOPS[0]), 1, request.id)
    run_id = await pending_run(request)
    graph = build_graph(harness.persistence.checkpointer, harness.persistence.store)
    async with harness.runner(graph, Observer()) as runner:
        await runner.execute_run(run_id)
        assert (await harness.run(run_id)).status in ("completed", "awaiting_approval")
        state = await graph.aget_state(runner.run_config(run_id, None, NoopObserver()))
    assert state.values["inventory"].known is False
    assert state.values["request"].quotation_count == 1
    # The primary model failed once, then the fallback answered.
    assert calls.count["planner"] == 2
    assert state.values["run_warnings"] == []


async def test_no_run_locks_remain(harness: Harness) -> None:
    async with AsyncSession(harness.engine) as session:
        held = await session.scalar(
            select(func.count())
            .select_from(text("pg_locks"))
            .where(text("classid = 2 AND granted"))
            .where(text("locktype = 'advisory'"))
            .where(
                text("database = (SELECT oid FROM pg_database WHERE datname = current_database())")
            )
        )
    assert held == 0
