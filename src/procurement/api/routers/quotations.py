"""Quotation upload, list and delete for draft requests, and the supplier picker."""

import asyncio
from datetime import datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from procurement.api.access import owned_request, visible_request
from procurement.api.container import Container
from procurement.api.deps import ContainerDep, SessionDep, require_scopes
from procurement.audit.service import AuditEvent
from procurement.auth.protocol import Principal
from procurement.db.erp import SupplierOption, active_supplier, active_suppliers
from procurement.db.models import PurchaseRequest, QuotationDocument
from procurement.quotations.storage import (
    FileTooLarge,
    NotAPdf,
    QuotationStore,
    ReceivedFile,
    UnreadablePdf,
    count_pages,
    display_filename,
)
from procurement.schemas.domain import PlainText

router = APIRouter(prefix="/requests/{request_id}/quotations", tags=["quotations"])
suppliers_router = APIRouter(prefix="/suppliers", tags=["suppliers"])

Reader = Annotated[Principal, require_scopes("requests:read")]
Writer = Annotated[Principal, require_scopes("requests:write")]


class QuotationOut(BaseModel):
    id: UUID
    supplier_id: int
    supplier_name: str
    original_filename: str
    file_hash: str
    size_bytes: int
    page_count: int
    created_at: datetime


def _out(document: QuotationDocument, supplier_name: str) -> QuotationOut:
    columns = {
        name: getattr(document, name)
        for name in QuotationOut.model_fields
        if name != "supplier_name"
    }
    return QuotationOut(**columns, supplier_name=supplier_name)


def _require_draft(request: PurchaseRequest) -> None:
    if request.status != "draft":
        raise HTTPException(409, "quotations can only be changed while the request is a draft")


@router.post("", status_code=201)
async def upload_quotation(
    request_id: UUID,
    file: UploadFile,
    supplier_id: Annotated[int, Form(ge=1, le=2_147_483_647)],
    principal: Writer,
    session: SessionDep,
    container: ContainerDep,
) -> QuotationOut:
    settings = container.settings
    _require_draft(await owned_request(session, principal, request_id))
    await session.rollback()
    store = QuotationStore(settings.quotation_store_dir)
    try:
        async with store.receive(file, settings.upload_max_bytes) as received:
            pages = await asyncio.to_thread(count_pages, received.path)
            if pages > settings.upload_max_pages:
                raise HTTPException(422, f"the PDF has more than {settings.upload_max_pages} pages")
            document, supplier = await _attach(
                session, container, store, principal, request_id, received, supplier_id, pages, file
            )
    except FileTooLarge as error:
        raise HTTPException(413, str(error)) from error
    except NotAPdf as error:
        raise HTTPException(415, str(error)) from error
    except UnreadablePdf as error:
        raise HTTPException(422, str(error)) from error
    await _audit(container, principal, "quotation_uploaded", document)
    return _out(document, supplier.name)


async def _attach(
    session: AsyncSession,
    container: Container,
    store: QuotationStore,
    principal: Principal,
    request_id: UUID,
    received: ReceivedFile,
    supplier_id: int,
    pages: int,
    file: UploadFile,
) -> tuple[QuotationDocument, SupplierOption]:
    """Check the attachment rules under a lock on the request, then store file and row."""
    _require_draft(await owned_request(session, principal, request_id, lock=True))
    attached = select(QuotationDocument.file_hash).where(QuotationDocument.request_id == request_id)
    hashes = set(await session.scalars(attached))
    if received.sha256 in hashes:
        raise HTTPException(409, "this file is already attached")
    if len(hashes) >= container.settings.upload_max_files:
        raise HTTPException(409, f"at most {container.settings.upload_max_files} files are allowed")
    supplier = await active_supplier(session, supplier_id)
    if supplier is None:
        raise HTTPException(422, "unknown or inactive supplier")
    document = QuotationDocument(
        id=uuid4(),
        request_id=request_id,
        supplier_id=supplier_id,
        original_filename=display_filename(file.filename),
        file_hash=received.sha256,
        storage_path=store.keep(received, request_id),
        size_bytes=received.size_bytes,
        page_count=pages,
        uploaded_by=principal.user_id,
    )
    session.add(document)
    try:
        await session.commit()
    except Exception as error:
        await session.rollback()
        await _drop_unreferenced(session, store, request_id, received.sha256)
        if isinstance(error, IntegrityError):
            raise HTTPException(409, "this file is already attached") from error
        raise
    await session.refresh(document)
    return document, supplier


async def _drop_unreferenced(
    session: AsyncSession, store: QuotationStore, request_id: UUID, file_hash: str
) -> None:
    # The lock keeps an upload of the same file from storing it between the count and the delete.
    await session.execute(
        select(PurchaseRequest.id).where(PurchaseRequest.id == request_id).with_for_update()
    )
    references = await session.scalar(
        select(func.count()).where(
            QuotationDocument.request_id == request_id, QuotationDocument.file_hash == file_hash
        )
    )
    if not references:
        store.delete(request_id, file_hash)
    await session.rollback()


@router.get("")
async def list_quotations(
    request_id: UUID, principal: Reader, session: SessionDep
) -> list[QuotationOut]:
    await visible_request(session, principal, request_id)
    documents = await session.scalars(
        select(QuotationDocument)
        .where(QuotationDocument.request_id == request_id)
        .order_by(QuotationDocument.created_at, QuotationDocument.id)
    )
    names = {supplier.id: supplier.name for supplier in await active_suppliers(session, None)}
    return [
        _out(document, names.get(document.supplier_id, f"supplier {document.supplier_id}"))
        for document in documents
    ]


@router.delete("/{document_id}", status_code=204)
async def delete_quotation(
    request_id: UUID,
    document_id: UUID,
    principal: Writer,
    session: SessionDep,
    container: ContainerDep,
) -> None:
    _require_draft(await owned_request(session, principal, request_id, lock=True))
    document = await session.scalar(
        select(QuotationDocument).where(
            QuotationDocument.id == document_id, QuotationDocument.request_id == request_id
        )
    )
    if document is None:
        raise HTTPException(404, "quotation not found")
    await session.delete(document)
    await session.commit()
    store = QuotationStore(container.settings.quotation_store_dir)
    await _drop_unreferenced(session, store, request_id, document.file_hash)
    await _audit(container, principal, "quotation_deleted", document)


async def _audit(
    container: Container, principal: Principal, event_type: str, document: QuotationDocument
) -> None:
    details = {
        "request_id": str(document.request_id),
        "document_id": str(document.id),
        "supplier_id": document.supplier_id,
        "file_hash": document.file_hash,
        "size_bytes": document.size_bytes,
        "page_count": document.page_count,
    }
    await container.audit.append(
        "api",
        AuditEvent(
            actor_type="user",
            actor_id=str(principal.user_id),
            event_type=event_type,
            resource=str(document.request_id),
            details=details,
        ),
    )


@suppliers_router.get("")
async def list_suppliers(
    _: Reader, session: SessionDep, category: PlainText | None = None
) -> list[SupplierOption]:
    return await active_suppliers(session, category)
