import hashlib
import io
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import psycopg
import pytest
from conftest import RecordingEngine, draft, superuser_dsn
from fastapi import FastAPI
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.formparsers import MultiPartParser

from procurement.api.container import Container
from procurement.api.middleware.body_limit import UploadBodyLimitMiddleware
from procurement.api.routers import quotations, requests
from procurement.db.models import AuditLog
from procurement.quotations.storage import QuotationStore, display_filename, storage_path

Auth = Callable[[str], dict[str, str]]
MB = 1024 * 1024


def make_pdf(pages: int = 1, text: str = "Quotation") -> bytes:
    buffer = io.BytesIO()
    canvas = Canvas(buffer)
    for number in range(pages):
        canvas.drawString(72, 720, f"{text} page {number + 1}")
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


@pytest.fixture
async def client(container: Container) -> AsyncIterator[httpx.AsyncClient]:
    settings = container.settings
    app = FastAPI()
    for router in (requests.router, quotations.router, quotations.suppliers_router):
        app.include_router(router)
    app.state.container = container
    app.state.run_engine = RecordingEngine()
    app.add_middleware(
        UploadBodyLimitMiddleware,
        max_bytes=settings.upload_max_bytes + settings.upload_body_slack_bytes,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


@pytest.fixture
def store(container: Container) -> Path:
    return container.settings.quotation_store_dir


@pytest.fixture
async def request_id(client: httpx.AsyncClient, auth: Auth) -> str:
    response = await client.post("/requests", json=draft(), headers=auth("requester"))
    identifier: str = response.json()["id"]
    return identifier


@pytest.fixture
def upload(client: httpx.AsyncClient, request_id: str, auth: Auth) -> Any:
    async def send(
        content: bytes, *, user: str = "requester", supplier: int = 1, name: str = "quote.pdf"
    ) -> httpx.Response:
        return await client.post(
            f"/requests/{request_id}/quotations",
            files={"file": (name, content, "application/pdf")},
            data={"supplier_id": str(supplier)},
            headers=auth(user),
        )

    return send


def stored_files(store: Path) -> list[Path]:
    return [path for path in store.rglob("*") if path.is_file()] if store.exists() else []


async def test_upload_list_delete(
    client: httpx.AsyncClient,
    container: Container,
    store: Path,
    request_id: str,
    upload: Any,
    auth: Auth,
) -> None:
    content = make_pdf(2)
    sha256 = hashlib.sha256(content).hexdigest()
    created = await upload(content)
    assert created.status_code == 201
    body = created.json()
    assert (body["file_hash"], body["page_count"], body["size_bytes"]) == (sha256, 2, len(content))
    assert body["supplier_name"] == "Zentavo Compute Pvt. Ltd."
    assert (store / request_id / f"{sha256}.pdf").read_bytes() == content
    assert (await upload(content)).status_code == 409

    url = f"/requests/{request_id}/quotations"
    for user in ("requester", "approver", "admin"):
        listed = await client.get(url, headers=auth(user))
        assert [row["id"] for row in listed.json()] == [body["id"]]

    target = f"{url}/{body['id']}"
    assert (await client.delete(target, headers=auth("approver"))).status_code == 403
    assert (await client.delete(target, headers=auth("requester"))).status_code == 204
    assert (await client.delete(target, headers=auth("requester"))).status_code == 404
    assert stored_files(store) == []

    async with AsyncSession(container.audit_engine) as session:
        query = select(AuditLog).where(AuditLog.resource == request_id).order_by(AuditLog.chain_seq)
        rows = (await session.scalars(query)).all()
    assert [row.event_type for row in rows] == ["quotation_uploaded", "quotation_deleted"]
    assert sha256 in rows[0].canonical
    assert "%PDF" not in rows[0].canonical


async def test_eleventh_file_is_refused(upload: Any, store: Path) -> None:
    for number in range(10):
        assert (await upload(make_pdf(text=f"file {number}"))).status_code == 201
    assert (await upload(make_pdf(text="one too many"))).status_code == 409
    assert len(stored_files(store)) == 10


@pytest.mark.parametrize(
    ("content", "changes", "status"),
    [
        (b"%PDF-" + b"x" * (10 * MB - 4), {}, 413),
        (b"just some text", {}, 415),
        (b"", {}, 415),
        (make_pdf(21), {}, 422),
        (make_pdf()[:60], {}, 422),
        (make_pdf(), {"supplier": 999}, 422),
        (make_pdf(), {"supplier": 15}, 422),
        (make_pdf(), {"user": "approver"}, 403),
    ],
    ids=[
        "10MB+1",
        "text",
        "empty",
        "21-pages",
        "truncated",
        "unknown-supplier",
        "inactive-supplier",
        "approver",
    ],
)
async def test_rejections_store_nothing(
    client: httpx.AsyncClient,
    store: Path,
    request_id: str,
    upload: Any,
    auth: Auth,
    content: bytes,
    changes: dict[str, Any],
    status: int,
) -> None:
    assert (await upload(content, **changes)).status_code == status
    assert stored_files(store) == []
    listed = await client.get(f"/requests/{request_id}/quotations", headers=auth("requester"))
    assert listed.json() == []


async def test_another_requester_gets_404(
    client: httpx.AsyncClient, auth: Auth, store: Path
) -> None:
    foreign = await client.post("/requests", json=draft(), headers=auth("approver"))
    url = f"/requests/{foreign.json()['id']}/quotations"
    files = {"file": ("q.pdf", make_pdf(), "application/pdf")}
    response = await client.post(
        url, files=files, data={"supplier_id": "1"}, headers=auth("requester")
    )
    assert response.status_code == 404
    assert (await client.get(url, headers=auth("requester"))).status_code == 404
    assert stored_files(store) == []


async def test_no_changes_after_submit(
    client: httpx.AsyncClient, request_id: str, upload: Any, auth: Auth
) -> None:
    document = (await upload(make_pdf())).json()["id"]
    await client.post(f"/requests/{request_id}/submit", headers=auth("requester"))
    assert (await upload(make_pdf(text="late"))).status_code == 409
    target = f"/requests/{request_id}/quotations/{document}"
    assert (await client.delete(target, headers=auth("requester"))).status_code == 409


@pytest.fixture
def parser_calls(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []
    original = MultiPartParser.parse

    async def spy(self: MultiPartParser) -> Any:
        calls.append(1)
        return await original(self)

    monkeypatch.setattr(MultiPartParser, "parse", spy)
    return calls


async def test_declared_oversize_is_refused_before_parsing(
    client: httpx.AsyncClient, request_id: str, auth: Auth, store: Path, parser_calls: list[int]
) -> None:
    headers = {
        **auth("requester"),
        "Content-Length": str(50 * MB),
        "Content-Type": "multipart/form-data; boundary=x",
    }
    response = await client.post(
        f"/requests/{request_id}/quotations", content=b"--x", headers=headers
    )
    assert response.status_code == 413
    assert parser_calls == []
    assert not store.exists()


@pytest.mark.parametrize("declared", [None, "1000"], ids=["chunked", "understated"])
async def test_undeclared_oversize_is_cut_off_at_the_cap(
    client: httpx.AsyncClient, request_id: str, auth: Auth, store: Path, declared: str | None
) -> None:
    sent = 0

    async def body() -> AsyncIterator[bytes]:
        nonlocal sent
        yield (
            b'--x\r\nContent-Disposition: form-data; name="file"; filename="q.pdf"\r\n'
            b"Content-Type: application/pdf\r\n\r\n%PDF-"
        )
        for _ in range(11 * 16):
            sent += MB // 16
            yield b"x" * (MB // 16)
        yield b"\r\n--x--\r\n"

    headers = {**auth("requester"), "Content-Type": "multipart/form-data; boundary=x"}
    if declared:
        headers["Content-Length"] = declared
    response = await client.post(
        f"/requests/{request_id}/quotations", content=body(), headers=headers
    )
    assert response.status_code == 413
    assert sent <= 10 * MB + 2 * 65536
    assert stored_files(store) == []


async def test_hostile_filename_never_reaches_the_path(
    store: Path, tmp_path: Path, request_id: str, upload: Any
) -> None:
    content = make_pdf()
    body = (await upload(content, name="../../etc/passwd.pdf")).json()
    assert body["original_filename"] == "passwd.pdf"
    expected = store / request_id / f"{hashlib.sha256(content).hexdigest()}.pdf"
    assert [path for path in tmp_path.rglob("*") if path.is_file()] == [expected]


async def test_supplier_picker(client: httpx.AsyncClient, auth: Auth) -> None:
    params = {"category": "laptops"}
    rows = (await client.get("/suppliers", params=params, headers=auth("requester"))).json()
    assert {row["id"] for row in rows} == {1, 2, 3, 4}
    everyone = (await client.get("/suppliers", headers=auth("requester"))).json()
    assert 15 not in {row["id"] for row in everyone}
    assert (await client.get("/suppliers")).status_code == 401


def test_storage_path_accepts_only_a_uuid_and_a_hash() -> None:
    identifier = uuid4()
    assert storage_path(identifier, "a" * 64) == f"{identifier}/{'a' * 64}.pdf"
    for bad in ("../x", "A" * 64, "a" * 63):
        with pytest.raises(ValueError, match="sha256"):
            storage_path(identifier, bad)


def test_display_filename() -> None:
    assert display_filename("C:\\docs\\offer\x00\u202e.pdf") == "offer.pdf"
    assert display_filename(None) == display_filename("/") == "quotation.pdf"
    assert len(display_filename("x" * 400)) == 255


async def test_the_request_is_locked_while_a_file_is_removed(
    client: httpx.AsyncClient,
    request_id: str,
    upload: Any,
    auth: Auth,
    database: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Otherwise an upload of the same file at that moment would lose its stored copy."""
    document_id = (await upload(make_pdf(1))).json()["id"]
    remove = QuotationStore.delete
    refused: list[bool] = []

    def checked(self: QuotationStore, owner: UUID, file_hash: str) -> None:
        with psycopg.connect(superuser_dsn(database)) as other:
            try:
                other.execute(
                    "SELECT id FROM app.purchase_requests WHERE id = %s FOR UPDATE NOWAIT", [owner]
                )
            except psycopg.errors.LockNotAvailable:
                refused.append(True)
        remove(self, owner, file_hash)

    monkeypatch.setattr(QuotationStore, "delete", checked)
    url = f"/requests/{request_id}/quotations/{document_id}"
    assert (await client.delete(url, headers=auth("requester"))).status_code == 204
    assert refused == [True]
