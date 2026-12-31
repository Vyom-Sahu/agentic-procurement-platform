"""Audit log query and chain verification, for administrators."""

import json
from collections.abc import AsyncIterator
from datetime import MAXYEAR, MINYEAR, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse
from pydantic import AfterValidator, BaseModel

from procurement.api.deps import ContainerDep, require_scopes
from procurement.audit.service import ChainStatus
from procurement.auth.protocol import Principal
from procurement.schemas.domain import PlainText

router = APIRouter(prefix="/admin", tags=["admin"])

Admin = Annotated[Principal, require_scopes("admin:read")]


class AuditRow(BaseModel):
    id: int
    chain_id: str
    chain_seq: int
    ts: datetime
    actor_type: str
    actor_id: str
    event_type: str
    resource: str
    details: dict[str, Any]


class AuditPage(BaseModel):
    items: list[AuditRow]
    next_before_id: int | None


def _convertible(value: datetime) -> datetime:
    """Refuse the first and last year, which can leave the calendar when converted to UTC."""
    if not MINYEAR < value.year < MAXYEAR:
        raise ValueError(f"the year must be between {MINYEAR + 1} and {MAXYEAR - 1}")
    return value


@router.get("/audit")
async def list_audit(
    _: Admin,
    container: ContainerDep,
    actor_id: PlainText | None = None,
    event_type: PlainText | None = None,
    chain_id: PlainText | None = None,
    since: Annotated[datetime, AfterValidator(_convertible)] | None = None,
    before_id: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> AuditPage:
    """Newest first. Pass next_before_id as before_id to get the following page."""
    records = await container.audit.search(
        actor_id=actor_id,
        event_type=event_type,
        chain_id=chain_id,
        since=since,
        before_id=before_id,
        limit=limit + 1,
    )
    items = [
        AuditRow(
            **{name: getattr(row, name) for name in AuditRow.model_fields if name != "details"},
            details=json.loads(row.canonical)["details"],
        )
        for row in records[:limit]
    ]
    return AuditPage(items=items, next_before_id=items[-1].id if len(records) > limit else None)


@router.get("/audit/verify", response_model=dict[str, ChainStatus])
async def verify_audit(_: Admin, container: ContainerDep) -> StreamingResponse:
    """Verify every chain, streaming each result as soon as its chain has been walked."""

    async def body() -> AsyncIterator[str]:
        separator = "{"
        async for chain_id, status in container.audit.verify_all():
            yield f"{separator}{json.dumps(chain_id)}: {status.model_dump_json()}"
            separator = ", "
        yield "}"

    return StreamingResponse(body(), media_type="application/json")
