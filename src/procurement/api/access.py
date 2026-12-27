"""Visibility of purchase requests: requesters see their own, approvers and admins see all."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from procurement.auth.protocol import Principal
from procurement.db.models import PurchaseRequest


async def visible_request(
    session: AsyncSession, principal: Principal, request_id: UUID, *, lock: bool = False
) -> PurchaseRequest:
    """Load a request, or answer 404 so its existence is not revealed."""
    query = select(PurchaseRequest).where(PurchaseRequest.id == request_id)
    request = await session.scalar(query.with_for_update() if lock else query)
    if request is None or not (
        principal.sees_all_requests or request.requester_id == principal.user_id
    ):
        raise HTTPException(404, "request not found")
    return request


async def owned_request(
    session: AsyncSession, principal: Principal, request_id: UUID, *, lock: bool = False
) -> PurchaseRequest:
    """Load a request the caller created; other viewers get 403."""
    request = await visible_request(session, principal, request_id, lock=lock)
    if request.requester_id != principal.user_id:
        raise HTTPException(403, "only the requester may do this")
    return request
