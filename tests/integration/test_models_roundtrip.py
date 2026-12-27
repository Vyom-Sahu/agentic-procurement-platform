from datetime import date
from uuid import uuid4

import asyncpg
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from procurement.config import get_settings
from procurement.db.base import APP_SCHEMA, Base, create_engine
from procurement.db.models import (
    Approval,
    ProcurementDecisionRecord,
    PurchaseRequest,
    QuotationDocument,
    Run,
    RunEvent,
    User,
)

HASH = "a" * 64


def user() -> User:
    return User(
        id=uuid4(), email=f"{uuid4()}@test", name="T", password_hash="x", roles=["requester"]
    )


def purchase_request(owner: User) -> PurchaseRequest:
    return PurchaseRequest(
        id=uuid4(),
        requester_id=owner.id,
        title="Laptops",
        description="For the new team",
        category="laptops",
        sku="S",
        quantity=10,
        needed_by=date(2030, 1, 1),
        budget_inr=1234567.89,
    )


def document(request: PurchaseRequest) -> QuotationDocument:
    return QuotationDocument(
        request_id=request.id,
        supplier_id=1,
        original_filename="q.pdf",
        file_hash=HASH,
        storage_path=f"{request.id}/{HASH}.pdf",
        size_bytes=10,
        page_count=1,
        uploaded_by=request.requester_id,
    )


@pytest.fixture
async def run(app_engine: AsyncEngine) -> Run:
    """A committed run with its request and requester."""
    async with AsyncSession(app_engine, expire_on_commit=False) as session, session.begin():
        owner = user()
        session.add(owner)
        await session.flush()
        request = purchase_request(owner)
        session.add(request)
        await session.flush()
        new_run = Run(id=uuid4(), request_id=request.id)
        session.add(new_run)
    return new_run


async def test_every_table_round_trips(app_engine: AsyncEngine, run: Run) -> None:
    async with AsyncSession(app_engine) as session, session.begin():
        request = await session.get_one(PurchaseRequest, run.request_id)
        session.add_all(
            [
                document(request),
                RunEvent(run_id=run.id, seq=1, node="intake", event_type="x", payload={"a": 1}),
                Approval(run_id=run.id, payload={"total": 1}),
                ProcurementDecisionRecord(
                    run_id=run.id,
                    request_id=request.id,
                    recommendation={"x": 1},
                    chosen_supplier_id=1,
                    total_inr=1234567.89,
                ),
            ]
        )
    async with AsyncSession(app_engine) as session:
        request = await session.get_one(PurchaseRequest, run.request_id)
        assert type(request.budget_inr) is float
        assert request.budget_inr == 1234567.89
        assert request.status == "draft"
        decision = (
            await session.scalars(
                select(ProcurementDecisionRecord).where(ProcurementDecisionRecord.run_id == run.id)
            )
        ).one()
        assert type(decision.total_inr) is float
        stored = await session.get_one(Run, run.id)
        assert (stored.status, stored.events_dropped) == ("pending", 0)
        event = (await session.scalars(select(RunEvent).where(RunEvent.run_id == run.id))).one()
        assert event.payload == {"a": 1}


async def test_unique_constraints(app_engine: AsyncEngine, run: Run) -> None:
    async with AsyncSession(app_engine) as session:
        request = await session.get_one(PurchaseRequest, run.request_id)
        duplicates = [
            lambda: document(request),
            lambda: RunEvent(run_id=run.id, seq=7, event_type="x", payload={}),
            lambda: Approval(run_id=run.id, payload={}),
        ]
        for build in duplicates:
            async with session.begin_nested():
                session.add(build())
            with pytest.raises(IntegrityError):
                async with session.begin_nested():
                    session.add(build())


async def test_docs_writer_reads_only_the_quotation_table() -> None:
    connection = await asyncpg.connect(get_settings().dsn("docs"))
    try:
        await connection.fetch("SELECT * FROM app.quotation_documents")
        for statement in ("SELECT * FROM app.users", "DELETE FROM app.quotation_documents"):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await connection.execute(statement)
    finally:
        await connection.close()


async def test_models_and_migrations_agree() -> None:
    def diff(connection: Connection) -> list[object]:
        options = {
            "include_schemas": True,
            "include_name": lambda name, kind, _: kind != "schema" or name == APP_SCHEMA,
            "version_table_schema": APP_SCHEMA,
        }
        context = MigrationContext.configure(connection, opts=options)
        return list(compare_metadata(context, Base.metadata))

    engine = create_engine("admin")
    async with engine.connect() as connection:
        assert await connection.run_sync(diff) == []
    await engine.dispose()
