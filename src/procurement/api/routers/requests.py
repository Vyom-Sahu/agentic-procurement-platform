"""Purchase requests: create, list, read and submit.

Submitting records a pending run and hands it to the run engine. Startup recovery picks up pending
runs that were left behind.
"""

from datetime import date, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from procurement.api.access import owned_request, visible_request
from procurement.api.deps import ContainerDep, RunEngineDep, SessionDep, require_scopes
from procurement.audit.service import AuditEvent
from procurement.auth.protocol import Principal
from procurement.db.erp import product_category
from procurement.db.models import PurchaseRequest, QuotationDocument, Run
from procurement.ids import uuid7
from procurement.llm.fake import CANONICAL_SCENARIOS
from procurement.schemas.domain import PlainText, PurchaseRequestView

router = APIRouter(prefix="/requests", tags=["requests"])

LIST_LIMIT = 200
Reader = Annotated[Principal, require_scopes("requests:read")]
Writer = Annotated[Principal, require_scopes("requests:write")]


class RequestCreate(BaseModel):
    title: Annotated[PlainText, Field(min_length=1, max_length=200)]
    description: Annotated[PlainText, Field(max_length=4000)] = ""
    category: Annotated[PlainText, Field(min_length=1, max_length=100)]
    sku: Annotated[PlainText, Field(min_length=1, max_length=100)]
    quantity: Annotated[int, Field(gt=0, le=1_000_000)]
    needed_by: date
    budget_inr: Annotated[float, Field(ge=0.01, le=999_999_999_999.99, allow_inf_nan=False)]
    scenario: str | None = None

    @field_validator("needed_by")
    @classmethod
    def _in_the_future(cls, value: date) -> date:
        if value <= date.today():
            raise ValueError("needed_by must be after today")
        return value

    @field_validator("scenario")
    @classmethod
    def _known_scenario(cls, value: str | None) -> str | None:
        if value is not None and value not in CANONICAL_SCENARIOS:
            raise ValueError(f"scenario must be one of: {', '.join(CANONICAL_SCENARIOS)}")
        return value


class RequestOut(PurchaseRequestView):
    status: Literal["draft", "submitted"]
    created_at: datetime
    quotation_count: int

    @classmethod
    def build(cls, request: PurchaseRequest, quotation_count: int) -> Self:
        columns = {
            name: getattr(request, name) for name in cls.model_fields if name != "quotation_count"
        }
        return cls(**columns, quotation_count=quotation_count)


class SubmitResponse(BaseModel):
    run_id: UUID
    status: Literal["pending"] = "pending"


async def _count_quotations(session: AsyncSession, request_id: UUID) -> int:
    query = select(func.count()).where(QuotationDocument.request_id == request_id)
    return await session.scalar(query) or 0


@router.post("", status_code=201)
async def create_request(body: RequestCreate, principal: Writer, session: SessionDep) -> RequestOut:
    category = await product_category(session, body.sku)
    if category is None:
        raise HTTPException(422, f"unknown sku: {body.sku}")
    if category != body.category:
        raise HTTPException(422, f"sku {body.sku} belongs to category {category}")
    request = PurchaseRequest(requester_id=principal.user_id, **body.model_dump())
    session.add(request)
    await session.commit()
    await session.refresh(request)
    return RequestOut.build(request, 0)


@router.get("")
async def list_requests(
    principal: Reader, session: SessionDep, status: Literal["draft", "submitted"] | None = None
) -> list[RequestOut]:
    count = (
        select(func.count())
        .where(QuotationDocument.request_id == PurchaseRequest.id)
        .scalar_subquery()
    )
    query = select(PurchaseRequest, count).order_by(PurchaseRequest.created_at.desc())
    if not principal.sees_all_requests:
        query = query.where(PurchaseRequest.requester_id == principal.user_id)
    if status:
        query = query.where(PurchaseRequest.status == status)
    rows = await session.execute(query.limit(LIST_LIMIT))
    return [RequestOut.build(request, quotations) for request, quotations in rows]


@router.get("/{request_id}")
async def get_request(request_id: UUID, principal: Reader, session: SessionDep) -> RequestOut:
    request = await visible_request(session, principal, request_id)
    return RequestOut.build(request, await _count_quotations(session, request_id))


@router.post("/{request_id}/submit", status_code=202)
async def submit_request(
    request_id: UUID,
    principal: Writer,
    session: SessionDep,
    container: ContainerDep,
    engine: RunEngineDep,
) -> SubmitResponse:
    request = await owned_request(session, principal, request_id, lock=True)
    if request.status != "draft":
        raise HTTPException(409, "request is already submitted")
    if not await _count_quotations(session, request_id):
        raise HTTPException(422, "attach at least one quotation")
    request.status = "submitted"
    run = Run(id=uuid7(), request_id=request_id, status="pending")
    session.add(run)
    await session.commit()
    engine.dispatch_execute(run.id)
    await container.audit.append(
        "api",
        AuditEvent(
            actor_type="user",
            actor_id=str(principal.user_id),
            event_type="request_submitted",
            resource=str(request_id),
            details={"run_id": str(run.id)},
        ),
    )
    return SubmitResponse(run_id=run.id)
