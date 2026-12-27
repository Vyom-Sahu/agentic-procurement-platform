"""The only owner of graph execution.

Every stream of a run holds a slot and the run's advisory lock:
- Slots limit the runs executing at once. Others wait their turn, none is rejected.
- The lock lives on its own connection, so two processes can never drive the same run.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, Protocol
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from procurement.audit.service import AuditEvent, AuditService
from procurement.config import Settings
from procurement.db.base import create_engine
from procurement.db.models import Approval, PurchaseRequest, QuotationDocument, Run
from procurement.orchestration.events import RunEventObserver
from procurement.orchestration.state import ProcurementState
from procurement.schemas.domain import ApprovalDecision, PurchaseRequestView

logger = logging.getLogger(__name__)

AnyGraph = CompiledStateGraph[Any, Any, Any, Any]

# The first key separates run locks from the locks of the audit chains.
RUN_LOCK_CLASS = 2
_TRY_LOCK = text(f"SELECT pg_try_advisory_lock({RUN_LOCK_CLASS}, hashtext(:run_id))")
_UNLOCK = text(f"SELECT pg_advisory_unlock({RUN_LOCK_CLASS}, hashtext(:run_id))")
FIRST_LOCK_RETRY_S = 0.1
MAX_LOCK_RETRY_S = 1.0


class RunBusy(Exception):
    """The run is driven by someone else, or is not in the state this operation needs."""


class RunObserver(Protocol):
    """Receives what happens during one stream. Only aclose may wait."""

    def callbacks(self) -> list[BaseCallbackHandler]: ...

    def on_update(self, update: dict[str, Any]) -> None: ...

    def on_status(self, status: str) -> None: ...

    def on_resumed(self) -> None: ...

    async def aclose(self) -> None: ...


class NoopObserver:
    def callbacks(self) -> list[BaseCallbackHandler]:
        return []

    def on_update(self, update: dict[str, Any]) -> None:
        return None

    def on_status(self, status: str) -> None:
        return None

    def on_resumed(self) -> None:
        return None

    async def aclose(self) -> None:
        return None


class Runner:
    def __init__(
        self,
        settings: Settings,
        engine: AsyncEngine,
        audit: AuditService,
        graph_factory: Callable[[], AnyGraph],
        observer_factory: Callable[[UUID], Awaitable[RunObserver]] | None = None,
    ) -> None:
        self._settings = settings
        self._engine = engine
        self._audit = audit
        self._graph_factory = graph_factory
        self._observer_factory = observer_factory or self._record_events
        self._slots = asyncio.Semaphore(settings.max_concurrent_runs)
        self._lock_engine = create_engine(
            "app", settings, pool_size=settings.max_concurrent_runs, max_overflow=0
        )

    async def close(self) -> None:
        await self._lock_engine.dispose()

    async def _record_events(self, run_id: UUID) -> RunObserver:
        return await RunEventObserver.open(self._engine, run_id)

    async def execute_run(self, run_id: UUID) -> None:
        """Run a pending run until it ends or waits for an approval."""
        await self._run(run_id, "pending", self._first_input)

    async def resume_run(self, run_id: UUID, decision: ApprovalDecision) -> None:
        """Continue a run that waits for an approval.

        The decision can arrive while the pausing stream is still writing its last events, so this
        waits for the lock instead of giving up at once.
        """

        async def resume(run_id: UUID, graph: AnyGraph, config: RunnableConfig) -> Any:
            return Command(resume=decision.model_dump(mode="json"))

        wait_s = self._settings.resume_lock_wait_s
        await self._run(run_id, "awaiting_approval", resume, resumed=True, lock_wait_s=wait_s)

    async def resume_in_place(self, run_id: UUID) -> None:
        """Continue a run whose process died. Used only by the startup recovery."""
        await self._run(run_id, "running", self._recovered_input, resumed=True)

    def run_config(
        self, run_id: UUID, scenario: str | None, observer: RunObserver
    ) -> RunnableConfig:
        return {
            "configurable": {"thread_id": str(run_id), "fake_scenario": scenario},
            "metadata": {"fake_scenario": scenario},
            "callbacks": observer.callbacks(),
            # Above what the router's own loop guard allows, so that the guard acts first.
            "recursion_limit": 2 * self._settings.max_plan_iterations + 10,
        }

    async def _run(
        self,
        run_id: UUID,
        expected: str,
        make_input: Callable[[UUID, AnyGraph, RunnableConfig], Awaitable[Any]],
        *,
        resumed: bool = False,
        lock_wait_s: float = 0,
    ) -> None:
        async with self._slots, self._locked(run_id, lock_wait_s):
            observer = await self._observer_factory(run_id)
            try:
                scenario = await self._claim(run_id, expected)
                if expected != "running":
                    observer.on_status("running")
                if resumed:
                    observer.on_resumed()
                try:
                    graph = self._graph_factory()
                    config = self.run_config(run_id, scenario, observer)
                    graph_input = await make_input(run_id, graph, config)
                    async for change in graph.astream(graph_input, config, stream_mode="updates"):
                        observer.on_update(change)
                    status = await self._settle(run_id, graph, config)
                except Exception as error:
                    logger.exception("run %s failed", run_id)
                    status = await self._finish(
                        run_id, "failed", f"exception:{type(error).__name__}"
                    )
                observer.on_status(status)
            finally:
                await observer.aclose()

    @asynccontextmanager
    async def _locked(self, run_id: UUID, wait_s: float) -> AsyncIterator[None]:
        async with self._lock_engine.connect() as connection:
            # Without autocommit the lock would keep a transaction open for the whole run.
            await connection.execution_options(isolation_level="AUTOCOMMIT")
            if not await self._acquire(connection, run_id, wait_s):
                logger.info("run %s is locked by another stream", run_id)
                raise RunBusy("locked")
            try:
                yield
            finally:
                await connection.execute(_UNLOCK, {"run_id": str(run_id)})

    @staticmethod
    async def _acquire(connection: AsyncConnection, run_id: UUID, wait_s: float) -> bool:
        deadline, delay = time.monotonic() + wait_s, FIRST_LOCK_RETRY_S
        while not await connection.scalar(_TRY_LOCK, {"run_id": str(run_id)}):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            await asyncio.sleep(min(delay, remaining))
            delay = min(2 * delay, MAX_LOCK_RETRY_S)
        return True

    async def _claim(self, run_id: UUID, expected: str) -> str | None:
        """Move the run from the expected status to running; return its scenario."""
        async with AsyncSession(self._engine) as session, session.begin():
            request_id = await session.scalar(
                update(Run)
                .where(Run.id == run_id, Run.status == expected)
                .values(status="running", started_at=func.coalesce(Run.started_at, func.now()))
                .returning(Run.request_id)
            )
            if request_id is None:
                raise RunBusy(f"run is not {expected}")
            query = select(PurchaseRequest.scenario).where(PurchaseRequest.id == request_id)
            scenario: str | None = await session.scalar(query)
            return scenario

    async def _first_input(
        self, run_id: UUID, graph: AnyGraph, config: RunnableConfig
    ) -> ProcurementState:
        async with AsyncSession(self._engine) as session:
            run = await session.get_one(Run, run_id)
            request = await session.get_one(PurchaseRequest, run.request_id)
            quotations = await session.scalar(
                select(func.count()).where(QuotationDocument.request_id == request.id)
            )
        columns = {
            name: getattr(request, name)
            for name in PurchaseRequestView.model_fields
            if name != "quotation_count"
        }
        return {
            "request_id": str(request.id),
            "request": PurchaseRequestView(**columns, quotation_count=quotations or 0),
            "iteration_count": 0,
            "failure": None,
            "errors": [],
            "run_warnings": [],
        }

    async def _recovered_input(self, run_id: UUID, graph: AnyGraph, config: RunnableConfig) -> Any:
        """Continue from the last checkpoint, wherever the process died."""
        state = await graph.aget_state(config)
        if not state.values:
            return await self._first_input(run_id, graph, config)
        if state.interrupts:
            async with AsyncSession(self._engine) as session:
                approval = await session.scalar(select(Approval).where(Approval.run_id == run_id))
            if approval is not None and approval.status != "open":
                return Command(resume=approval_decision(approval).model_dump(mode="json"))
        return None

    async def _settle(self, run_id: UUID, graph: AnyGraph, config: RunnableConfig) -> str:
        """Store the outcome of a finished stream and return the new run status."""
        state = await graph.aget_state(config)
        if state.interrupts:
            async with AsyncSession(self._engine) as session, session.begin():
                await session.execute(
                    insert(Approval)
                    .values(run_id=run_id, status="open", payload=state.interrupts[0].value)
                    .on_conflict_do_nothing(index_elements=[Approval.run_id])
                )
                await session.execute(
                    update(Run).where(Run.id == run_id).values(status="awaiting_approval")
                )
            await self._record(run_id, "awaiting_approval", None)
            return "awaiting_approval"
        if failure := state.values.get("failure"):
            return await self._finish(run_id, "failed", failure.reason)
        return await self._finish(run_id, "completed", None)

    async def _finish(self, run_id: UUID, status: str, error: str | None) -> str:
        async with AsyncSession(self._engine) as session, session.begin():
            await session.execute(
                update(Run)
                .where(Run.id == run_id)
                .values(status=status, error=error, finished_at=func.now())
            )
        await self._record(run_id, status, error)
        return status

    async def _record(self, run_id: UUID, status: str, error: str | None) -> None:
        event = AuditEvent(
            actor_type="system",
            actor_id="runner",
            event_type=f"run_{status}",
            resource=str(run_id),
            details={"error": error},
        )
        try:
            await self._audit.append("orchestrator", event)
        except Exception:
            # The outcome is already committed; a missing record must not turn it into a failure.
            logger.exception("audit write failed for run %s", run_id)


def approval_decision(approval: Approval) -> ApprovalDecision:
    """The decision stored in a decided approval."""
    decision = "approve" if approval.status == "approved" else "reject"
    return ApprovalDecision.model_validate({"decision": decision, "comment": approval.comment})
