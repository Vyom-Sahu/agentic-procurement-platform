"""Approvals: the queue, the details and the decision.

Nobody decides their own request, whatever their role. The first decision wins; the run then
continues in the background.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from procurement.api.deps import ContainerDep, RunEngineDep, SessionDep, require_scopes
from procurement.audit.service import AuditEvent
from procurement.auth.protocol import Principal
from procurement.db.models import Approval, PurchaseRequest, Run
from procurement.schemas.domain import ApprovalDecision, ApprovalRequest

router = APIRouter(prefix="/approvals", tags=["approvals"])

LIST_LIMIT = 200
SELF_DECISION = "approvers cannot decide their own requests"
Reader = Annotated[Principal, require_scopes("requests:read")]
Decider = Annotated[Principal, require_scopes("approvals:decide")]
ApprovalStatus = Literal["open", "approved", "rejected"]


class ApprovalSummary(BaseModel):
    id: UUID
    status: ApprovalStatus
    run_id: UUID
    run_status: str
    request_id: UUID
    request_title: str
    requester_id: UUID
    requested_at: datetime
    summary: str
    total_inr: float
    budget_inr: float
    over_budget: bool


class ApprovalDetail(ApprovalSummary):
    payload: ApprovalRequest
    can_decide: bool
    decided_by: UUID | None
    decided_at: datetime | None
    comment: str | None


class DecisionAccepted(BaseModel):
    approval_id: UUID
    approval_status: ApprovalStatus
    run_id: UUID
    run_status: str


def _summary(approval: Approval, run: Run, request: PurchaseRequest) -> ApprovalSummary:
    payload = ApprovalRequest.model_validate(approval.payload)
    return ApprovalSummary(
        id=approval.id,
        status=approval.status,  # type: ignore[arg-type]
        run_id=run.id,
        run_status=run.status,
        request_id=request.id,
        request_title=request.title,
        requester_id=request.requester_id,
        requested_at=request.created_at,
        summary=payload.summary,
        total_inr=payload.total_inr,
        budget_inr=payload.budget_inr,
        over_budget=payload.over_budget,
    )


async def _visible_approval(
    session: AsyncSession, principal: Principal, approval_id: UUID
) -> tuple[Approval, Run, PurchaseRequest]:
    query = (
        select(Approval, Run, PurchaseRequest)
        .join(Run, Run.id == Approval.run_id)
        .join(PurchaseRequest, PurchaseRequest.id == Run.request_id)
        .where(Approval.id == approval_id)
    )
    if not principal.sees_all_requests:
        query = query.where(PurchaseRequest.requester_id == principal.user_id)
    row = (await session.execute(query)).one_or_none()
    if row is None:
        raise HTTPException(404, "approval not found")
    approval, run, request = row
    return approval, run, request


@router.get("")
async def list_approvals(
    principal: Decider, session: SessionDep, status: ApprovalStatus = "open"
) -> list[ApprovalSummary]:
    """Approvals the caller may decide, oldest first: never those of their own requests."""
    rows = await session.execute(
        select(Approval, Run, PurchaseRequest)
        .join(Run, Run.id == Approval.run_id)
        .join(PurchaseRequest, PurchaseRequest.id == Run.request_id)
        .where(Approval.status == status, PurchaseRequest.requester_id != principal.user_id)
        .order_by(Run.id)
        .limit(LIST_LIMIT)
    )
    return [_summary(approval, run, request) for approval, run, request in rows]


@router.get("/{approval_id}")
async def get_approval(approval_id: UUID, principal: Reader, session: SessionDep) -> ApprovalDetail:
    approval, run, request = await _visible_approval(session, principal, approval_id)
    is_requester = request.requester_id == principal.user_id
    return ApprovalDetail(
        **_summary(approval, run, request).model_dump(),
        payload=ApprovalRequest.model_validate(approval.payload),
        can_decide="approvals:decide" in principal.scopes and not is_requester,
        decided_by=approval.decided_by,
        decided_at=approval.decided_at,
        comment=approval.comment,
    )


@router.post("/{approval_id}/decision", status_code=202)
async def decide(
    approval_id: UUID,
    decision: ApprovalDecision,
    principal: Decider,
    session: SessionDep,
    container: ContainerDep,
    engine: RunEngineDep,
) -> DecisionAccepted:
    _, run, request = await _visible_approval(session, principal, approval_id)
    if request.requester_id == principal.user_id:
        raise HTTPException(403, SELF_DECISION)
    status: ApprovalStatus = "approved" if decision.decision == "approve" else "rejected"
    decided = await session.scalar(
        update(Approval)
        .where(Approval.id == approval_id, Approval.status == "open")
        .values(
            status=status,
            decided_by=principal.user_id,
            decided_at=func.now(),
            comment=decision.comment,
        )
        .returning(Approval.id)
        .execution_options(synchronize_session=False)
    )
    if decided is None:
        raise HTTPException(409, "approval is already decided")
    await session.commit()
    engine.dispatch_resume(run.id, decision)
    await container.audit.append(
        "api",
        AuditEvent(
            actor_type="user",
            actor_id=str(principal.user_id),
            event_type="approval_decided",
            resource=str(approval_id),
            details={"decision": decision.decision, "run_id": str(run.id)},
        ),
    )
    return DecisionAccepted(
        approval_id=approval_id, approval_status=status, run_id=run.id, run_status=run.status
    )
