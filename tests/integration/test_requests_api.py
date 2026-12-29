from collections.abc import AsyncIterator, Callable
from datetime import date
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from conftest import RecordingEngine, draft, user_id
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from procurement.api.container import Container
from procurement.api.routers import requests as requests_router
from procurement.db.models import AuditLog, QuotationDocument, Run

Auth = Callable[[str], dict[str, str]]


@pytest.fixture
def engine() -> RecordingEngine:
    return RecordingEngine()


@pytest.fixture
async def client(container: Container, engine: RecordingEngine) -> AsyncIterator[httpx.AsyncClient]:
    app = FastAPI()
    app.include_router(requests_router.router)
    app.state.container = container
    app.state.run_engine = engine
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


async def create(client: httpx.AsyncClient, headers: dict[str, str], **changes: Any) -> str:
    response = await client.post("/requests", json=draft(**changes), headers=headers)
    assert response.status_code == 201, response.text
    identifier: str = response.json()["id"]
    return identifier


async def attach(container: Container, request_id: str) -> None:
    async with AsyncSession(container.app_engine) as session, session.begin():
        session.add(
            QuotationDocument(
                request_id=UUID(request_id),
                supplier_id=1,
                original_filename="q.pdf",
                file_hash=uuid4().hex * 2,
                storage_path="unused",
                size_bytes=1,
                page_count=1,
                uploaded_by=user_id("requester"),
            )
        )


async def test_create_attach_submit(
    client: httpx.AsyncClient, container: Container, engine: RecordingEngine, auth: Auth
) -> None:
    headers = auth("requester")
    request_id = await create(client, headers)
    submit = f"/requests/{request_id}/submit"

    refused = await client.post(submit, headers=headers)
    assert (refused.status_code, refused.json()) == (
        422,
        {"detail": "attach at least one quotation"},
    )
    await attach(container, request_id)
    accepted = await client.post(submit, headers=headers)
    assert accepted.status_code == 202
    run_id = UUID(accepted.json()["run_id"])
    assert run_id.version == 7
    assert (await client.post(submit, headers=headers)).status_code == 409
    assert engine.executed == [run_id]

    async with AsyncSession(container.app_engine) as session:
        run = await session.get_one(Run, run_id)
        assert (run.status, str(run.request_id)) == ("pending", request_id)
        assert run.started_at is None
    async with AsyncSession(container.audit_engine) as session:
        rows = (
            await session.scalars(select(AuditLog).where(AuditLog.resource == request_id))
        ).all()
        assert [row.event_type for row in rows] == ["request_submitted"]
        assert rows[0].actor_id == str(user_id("requester"))
    shown = (await client.get(f"/requests/{request_id}", headers=headers)).json()
    assert (shown["status"], shown["quotation_count"], shown["budget_inr"]) == (
        "submitted",
        1,
        1200000.5,
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"quantity": 0},
        {"budget_inr": 0},
        {"budget_inr": 0.001},
        {"budget_inr": 999999999999.999},
        {"title": "a\x00b"},
        {"needed_by": date.today().isoformat()},
        {"category": "office-chairs"},
        {"category": "unknown"},
        {"sku": "NO-SUCH-SKU"},
        {"scenario": "no-such-scenario"},
        {"title": ""},
    ],
    ids=lambda changes: next(iter(changes)),
)
async def test_invalid_requests(
    client: httpx.AsyncClient, auth: Auth, changes: dict[str, Any]
) -> None:
    response = await client.post("/requests", json=draft(**changes), headers=auth("requester"))
    assert response.status_code == 422


async def test_scenario_without_its_own_fixture_file_is_accepted(
    client: httpx.AsyncClient, auth: Auth
) -> None:
    await create(client, auth("requester"), scenario="demo-repeat")


async def test_visibility(client: httpx.AsyncClient, container: Container, auth: Auth) -> None:
    mine = await create(client, auth("requester"))
    other = await create(client, auth("approver"))

    assert (await client.get(f"/requests/{other}", headers=auth("requester"))).status_code == 404
    submit = f"/requests/{other}/submit"
    assert (await client.post(submit, headers=auth("requester"))).status_code == 404
    listed = (await client.get("/requests", headers=auth("requester"))).json()
    assert {row["requester_id"] for row in listed} == {str(user_id("requester"))}
    for role in ("approver", "admin"):
        assert (await client.get(f"/requests/{mine}", headers=auth(role))).status_code == 200
        ids = {row["id"] for row in (await client.get("/requests", headers=auth(role))).json()}
        assert {mine, other} <= ids
    await attach(container, mine)
    foreign = await client.post(f"/requests/{mine}/submit", headers=auth("approver"))
    assert foreign.status_code == 403
    assert (await client.get("/requests")).status_code == 401


async def test_status_filter(client: httpx.AsyncClient, container: Container, auth: Auth) -> None:
    headers = auth("requester")
    submitted, still_draft = await create(client, headers), await create(client, headers)
    await attach(container, submitted)
    await client.post(f"/requests/{submitted}/submit", headers=headers)
    for status, present, absent in (
        ("submitted", submitted, still_draft),
        ("draft", still_draft, submitted),
    ):
        rows = (await client.get("/requests", params={"status": status}, headers=headers)).json()
        ids = {row["id"] for row in rows}
        assert present in ids
        assert absent not in ids
