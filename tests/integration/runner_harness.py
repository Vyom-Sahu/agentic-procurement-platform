"""Builds runners over the test database and reads what they store."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from pause_graph import build_pause_graph
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from procurement.audit.service import AuditService
from procurement.config import get_settings
from procurement.db.models import Approval, Run, RunEvent
from procurement.orchestration.graph import build_graph
from procurement.orchestration.persistence import Persistence
from procurement.orchestration.runner import AnyGraph, NoopObserver, Runner

LOCKS = text(
    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = 2 "
    "AND objid = CAST(hashtext(:run_id) AS oid) AND granted"
)


class Harness:
    """Runners over one database, with access to what they store."""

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

    def real_graph(self) -> AnyGraph:
        return build_graph(self.persistence.checkpointer, self.persistence.store)

    @asynccontextmanager
    async def recording_runner(self, graph: AnyGraph | None = None) -> AsyncIterator[Runner]:
        """A runner with its default observer, which writes run_events."""
        chosen = graph or self.real_graph()
        runner = Runner(get_settings(), self.engine, self.audit, lambda: chosen)
        try:
            yield runner
        finally:
            await runner.close()

    async def events(self, run_id: UUID) -> list[RunEvent]:
        async with AsyncSession(self.engine) as session:
            query = select(RunEvent).where(RunEvent.run_id == run_id).order_by(RunEvent.seq)
            return list(await session.scalars(query))
