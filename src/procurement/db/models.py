"""Typed models of the app schema. Money columns load as float, matching the contracts."""

from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    CHAR,
    BigInteger,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from procurement.db.base import Base


def _enum(name: str, *values: str) -> Enum:
    return Enum(*values, name=name, schema="app")


Money = Numeric(14, 2, asdecimal=False)
RequestStatus = _enum("request_status", "draft", "submitted")
RunStatus = _enum("run_status", "pending", "running", "awaiting_approval", "completed", "failed")
ActorType = _enum("actor_type", "user", "agent", "mcp", "system")
ApprovalStatus = _enum("approval_status", "open", "approved", "rejected")


class User(Base):
    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text)
    roles: Mapped[list[str]] = mapped_column(ARRAY(Text))


class PurchaseRequest(Base):
    __tablename__ = "purchase_requests"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    requester_id: Mapped[UUID] = mapped_column(ForeignKey("app.users.id"), index=True)
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text)
    sku: Mapped[str] = mapped_column(Text)
    scenario: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[int]
    needed_by: Mapped[date]
    budget_inr: Mapped[float] = mapped_column(Money)
    status: Mapped[str] = mapped_column(RequestStatus, server_default="draft")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class QuotationDocument(Base):
    """An uploaded quotation; storage_path is always <request_id>/<file_hash>.pdf."""

    __tablename__ = "quotation_documents"
    __table_args__ = (UniqueConstraint("request_id", "file_hash"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    request_id: Mapped[UUID] = mapped_column(ForeignKey("app.purchase_requests.id"))
    supplier_id: Mapped[int]
    original_filename: Mapped[str] = mapped_column(String(255))
    file_hash: Mapped[str] = mapped_column(CHAR(64))
    storage_path: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int]
    page_count: Mapped[int]
    uploaded_by: Mapped[UUID] = mapped_column(ForeignKey("app.users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Run(Base):
    """One graph execution; id doubles as the LangGraph thread_id."""

    __tablename__ = "runs"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    request_id: Mapped[UUID] = mapped_column(ForeignKey("app.purchase_requests.id"), index=True)
    status: Mapped[str] = mapped_column(RunStatus, server_default="pending")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    events_dropped: Mapped[int] = mapped_column(server_default="0")


class RunEvent(Base):
    """Timeline entry; seq is the causal order, so readers sort by seq, never by id or ts."""

    __tablename__ = "run_events"
    __table_args__ = (UniqueConstraint("run_id", "seq"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("app.runs.id"))
    seq: Mapped[int] = mapped_column(BigInteger)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    node: Mapped[str | None] = mapped_column(Text)
    event_type: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)


class Approval(Base):
    __tablename__ = "approvals"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("app.runs.id"), unique=True)
    status: Mapped[str] = mapped_column(ApprovalStatus, server_default="open")
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    decided_by: Mapped[UUID | None] = mapped_column(ForeignKey("app.users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    comment: Mapped[str | None] = mapped_column(Text)


class ProcurementDecisionRecord(Base):
    __tablename__ = "procurement_decisions"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("app.runs.id"), unique=True)
    request_id: Mapped[UUID] = mapped_column(ForeignKey("app.purchase_requests.id"))
    recommendation: Mapped[dict[str, Any]] = mapped_column(JSONB)
    chosen_supplier_id: Mapped[int]
    total_inr: Mapped[float] = mapped_column(Money)
    po_id: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditLog(Base):
    """Hash-chained audit record; canonical is the exact text that was hashed."""

    __tablename__ = "audit_log"
    __table_args__ = (
        UniqueConstraint("chain_id", "chain_seq"),
        Index(None, "chain_id", "resource", "event_type"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    chain_id: Mapped[str] = mapped_column(Text)
    chain_seq: Mapped[int] = mapped_column(BigInteger)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor_type: Mapped[str] = mapped_column(ActorType)
    actor_id: Mapped[str] = mapped_column(Text)
    event_type: Mapped[str] = mapped_column(Text)
    resource: Mapped[str] = mapped_column(Text)
    canonical: Mapped[str] = mapped_column(Text)
    prev_hash: Mapped[bytes] = mapped_column(LargeBinary)
    record_hash: Mapped[bytes] = mapped_column(LargeBinary)
