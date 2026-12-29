"""Runs: status with usage, and the timeline. Requesters see the runs of their own requests."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from procurement.api.access import visible_request
from procurement.api.deps import ContainerDep, SessionDep, require_scopes
from procurement.auth.protocol import Principal
from procurement.db.models import Approval, PurchaseRequest, Run, RunEvent
from procurement.orchestration.usage import RunUsage, summarize_usage

router = APIRouter(prefix="/runs", tags=["runs"])

LIST_LIMIT = 200
Reader = Annotated[Principal, require_scopes("requests:read")]
RunStatus = Literal["pending", "running", "awaiting_approval", "completed", "failed"]


class RunSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    request_id: UUID
    status: RunStatus
    # The reason of a failed run, for example extraction:transport.
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None


class RunDetail(RunSummary):
    # The node that started last; null before the first node and after the end.
    current_node: str | None
    approval_id: UUID | None
    events_dropped: int
    usage: RunUsage


class TimelineEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    seq: int
    ts: datetime
    node: str | None
    event_type: str
    payload: dict[str, Any]


class TimelinePage(BaseModel):
    items: list[TimelineEvent]
    next_after_seq: int | None


async def _visible_run(session: AsyncSession, principal: Principal, run_id: UUID) -> Run:
    query = select(Run).join(PurchaseRequest, PurchaseRequest.id == Run.request_id)
    if not principal.sees_all_requests:
        query = query.where(PurchaseRequest.requester_id == principal.user_id)
    run = await session.scalar(query.where(Run.id == run_id))
    if run is None:
        raise HTTPException(404, "run not found")
    return run


async def _current_node(session: AsyncSession, run: Run) -> str | None:
    if run.finished_at is not None:
        return None
    node: str | None = await session.scalar(
        select(RunEvent.node)
        .where(RunEvent.run_id == run.id, RunEvent.event_type == "node_started")
        .order_by(RunEvent.seq.desc())
        .limit(1)
    )
    return node


@router.get("")
async def list_runs(request_id: UUID, principal: Reader, session: SessionDep) -> list[RunSummary]:
    """The runs of one request, newest first."""
    await visible_request(session, principal, request_id)
    query = select(Run).where(Run.request_id == request_id).order_by(Run.id.desc())
    runs = await session.scalars(query.limit(LIST_LIMIT))
    return [RunSummary.model_validate(run) for run in runs]


@router.get("/{run_id}")
async def get_run(
    run_id: UUID, principal: Reader, session: SessionDep, container: ContainerDep
) -> RunDetail:
    run = await _visible_run(session, principal, run_id)
    return RunDetail(
        **RunSummary.model_validate(run).model_dump(),
        current_node=await _current_node(session, run),
        approval_id=await session.scalar(select(Approval.id).where(Approval.run_id == run_id)),
        events_dropped=run.events_dropped,
        usage=await summarize_usage(session, run_id, container.settings),
    )


@router.get("/{run_id}/timeline")
async def get_timeline(
    run_id: UUID,
    principal: Reader,
    session: SessionDep,
    after_seq: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> TimelinePage:
    """In causal order. Pass next_after_seq as after_seq to get the following page."""
    await _visible_run(session, principal, run_id)
    query = select(RunEvent).where(RunEvent.run_id == run_id, RunEvent.seq > after_seq)
    events = (await session.scalars(query.order_by(RunEvent.seq).limit(limit + 1))).all()
    items = [TimelineEvent.model_validate(event) for event in events[:limit]]
    return TimelinePage(items=items, next_after_seq=items[-1].seq if len(events) > limit else None)
