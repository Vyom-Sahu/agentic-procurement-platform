"""Picks up runs that a stopped process left behind. Called once when the application starts.

Everything goes through the runner, so a run that is being driven elsewhere is never touched twice.
"""

import logging
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from procurement.db.models import Approval, Run
from procurement.orchestration.runner import RUN_LOCK_CLASS, approval_decision
from procurement.schemas.domain import ApprovalDecision

logger = logging.getLogger(__name__)

# Only looks at the locks. Trying to take one from a pooled connection could leave it held.
_IS_DRIVEN = text(f"""
    SELECT EXISTS (
        SELECT 1 FROM pg_locks
        WHERE locktype = 'advisory' AND classid = {RUN_LOCK_CLASS} AND granted
          AND objid = CAST(hashtext(:run_id) AS oid)
          AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
    )
""")


class Dispatcher(Protocol):
    """Starts work on a run in the background."""

    def dispatch_execute(self, run_id: UUID) -> None: ...

    def dispatch_resume(self, run_id: UUID, decision: ApprovalDecision) -> None: ...

    def dispatch_resume_in_place(self, run_id: UUID) -> None: ...


@dataclass
class RecoveryReport:
    resumed_in_place: list[UUID] = field(default_factory=list)
    executed: list[UUID] = field(default_factory=list)
    decisions_delivered: list[UUID] = field(default_factory=list)


async def reconcile_orphans(engine: AsyncEngine, dispatch: Dispatcher) -> RecoveryReport:
    report = RecoveryReport()
    async with AsyncSession(engine) as session:
        unfinished = await session.execute(
            select(Run, Approval)
            .outerjoin(Approval, Approval.run_id == Run.id)
            .where(Run.status.in_(("pending", "running", "awaiting_approval")))
            .order_by(Run.id)
        )
        for run, approval in unfinished.all():
            if await session.scalar(_IS_DRIVEN, {"run_id": str(run.id)}):
                continue
            if run.status == "running":
                dispatch.dispatch_resume_in_place(run.id)
                report.resumed_in_place.append(run.id)
            elif run.status == "pending":
                dispatch.dispatch_execute(run.id)
                report.executed.append(run.id)
            elif approval is not None and approval.status != "open":
                # The decision was stored, but the process stopped before the run continued.
                dispatch.dispatch_resume(run.id, approval_decision(approval))
                report.decisions_delivered.append(run.id)
    if report != RecoveryReport():
        logger.warning("recovering unfinished runs: %s", report)
    return report
