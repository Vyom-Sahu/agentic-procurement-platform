import hashlib
import io
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from conftest import superuser_dsn, user_id
from fastmcp import Client
from mcp_helpers import audit_rows, call, check_bearer_and_health, failure
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from procurement.config import get_settings
from procurement.db.models import PurchaseRequest, QuotationDocument
from procurement.mcp_servers.documents.extraction import FIXTURES, Extraction, FixtureExtractor
from procurement.mcp_servers.documents.server import build_server
from procurement.schemas.domain import ExtractedQuotation

SAMPLES = Path(__file__).resolve().parents[2] / "samples" / "quotations"
MANIFEST = json.loads((SAMPLES / "manifest.json").read_text())
FIRST = MANIFEST[0]
Upload = Callable[..., Awaitable[str]]


class CountingExtractor(FixtureExtractor):
    """The fixture extractor under any name, counting its calls."""

    def __init__(self, name: str = "fake", **changes: Any) -> None:
        super().__init__()
        self.name, self.calls, self._changes = name, 0, changes

    async def extract(self, pdf: bytes, file_hash: str) -> Extraction:
        self.calls += 1
        result = await super().extract(pdf, file_hash)
        changed = result.quotation.model_copy(update=self._changes)
        return Extraction(changed, 1200, 300)


def sample(entry: dict[str, Any]) -> bytes:
    return (SAMPLES / entry["filename"]).read_bytes()


@pytest.fixture(autouse=True)
async def empty_cache(database: str) -> None:
    connection = await asyncpg.connect(superuser_dsn(database))
    await connection.execute("DELETE FROM erp.quotation_extracts")
    await connection.close()


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("QUOTATION_STORE_DIR", str(tmp_path))
    get_settings.cache_clear()
    return tmp_path


@pytest.fixture
def upload(app_engine: AsyncEngine, store: Path) -> Upload:
    async def add(content: bytes, supplier_id: int, request_id: UUID | None = None) -> str:
        file_hash = hashlib.sha256(content).hexdigest()
        async with AsyncSession(app_engine) as session, session.begin():
            if request_id is None:
                request = PurchaseRequest(
                    id=(request_id := uuid4()),
                    requester_id=user_id("requester"),
                    title="t",
                    description="",
                    category="laptops",
                    sku="LAP-BIZ-14",
                    quantity=10,
                    needed_by=date(2030, 1, 1),
                    budget_inr=1.0,
                )
                session.add(request)
                await session.flush()
            document = QuotationDocument(
                id=uuid4(),
                request_id=request_id,
                supplier_id=supplier_id,
                original_filename="q.pdf",
                file_hash=file_hash,
                storage_path=f"{request_id}/{file_hash}.pdf",
                size_bytes=len(content),
                page_count=1,
                uploaded_by=user_id("requester"),
            )
            session.add(document)
            identifier = str(document.id)
        folder = store / str(request_id)
        folder.mkdir(exist_ok=True)
        (folder / f"{file_hash}.pdf").write_bytes(content)
        return identifier

    return add


@pytest.fixture
async def client(store: Path) -> AsyncIterator[Client[Any]]:
    async with Client(build_server(get_settings())) as connected:
        yield connected


@pytest.mark.parametrize("entry", MANIFEST, ids=lambda entry: entry["filename"])
async def test_samples_match_their_fixtures(
    client: Client[Any], upload: Upload, entry: dict[str, Any]
) -> None:
    document_id = await upload(sample(entry), entry["supplier_id"])
    result = await call(client, "extract_quotation", document_id=document_id)
    quotation = result["quotation"]
    fixture = ExtractedQuotation.model_validate_json(
        (FIXTURES / f"{entry['sha256']}.json").read_text(encoding="utf-8")
    )
    assert ExtractedQuotation.model_validate(quotation) == fixture
    assert (quotation["document_id"], quotation["file_hash"], quotation["supplier_id"]) == (
        document_id,
        entry["sha256"],
        entry["supplier_id"],
    )
    prefixes = [warning.split(":")[0] for warning in quotation["validation_warnings"]]
    assert prefixes == (["subtotal_mismatch"] if entry["has_arithmetic_error"] else [])
    assert result["cache_hit"] is False


async def test_second_call_is_served_from_the_cache(store: Path, upload: Upload) -> None:
    extractor = CountingExtractor()
    document_id = await upload(sample(FIRST), 1)
    async with Client(build_server(get_settings(), extractor)) as client:
        first = await call(client, "extract_quotation", document_id=document_id)
        second = await call(client, "extract_quotation", document_id=document_id)
    assert extractor.calls == 1
    assert first["quotation"] == second["quotation"]
    assert (first["usage"]["input_tokens"], first["usage"]["cache_hit"]) == (1200, False)
    assert second["cache_hit"] is True
    assert second["usage"] == {
        "model": "fake",
        "provider": "fake",
        "input_tokens": 0,
        "output_tokens": 0,
        "source": "mcp:documents",
        "cache_hit": True,
    }


async def test_cache_entries_belong_to_one_extractor(
    client: Client[Any], store: Path, upload: Upload
) -> None:
    document_id = await upload(sample(FIRST), 1)
    await call(client, "extract_quotation", document_id=document_id)
    live = CountingExtractor("claude-sonnet-5-6")
    async with Client(build_server(get_settings(), live)) as other:
        result = await call(other, "extract_quotation", document_id=document_id)
    assert (live.calls, result["cache_hit"]) == (1, False)


@pytest.mark.parametrize("wrong_first", [False, True])
async def test_supplier_and_warnings_come_from_each_upload(
    client: Client[Any], upload: Upload, wrong_first: bool
) -> None:
    results = {}
    for supplier_id in (2, 1) if wrong_first else (1, 2):
        document_id = await upload(sample(FIRST), supplier_id)
        results[supplier_id] = await call(client, "extract_quotation", document_id=document_id)
    assert {result["cache_hit"] for result in results.values()} == {True, False}
    for supplier_id, result in results.items():
        assert result["quotation"]["supplier_id"] == supplier_id
    assert results[1]["quotation"]["validation_warnings"] == []
    [warning] = results[2]["quotation"]["validation_warnings"]
    assert warning.startswith("supplier_name_mismatch:'Zentavo")


async def test_foreign_currency_is_reported(store: Path, upload: Upload) -> None:
    document_id = await upload(sample(FIRST), 1)
    server = build_server(get_settings(), CountingExtractor(currency="EUR"))
    async with Client(server) as client:
        result = await call(client, "extract_quotation", document_id=document_id)
    assert result["quotation"]["validation_warnings"] == ["currency_not_inr:EUR"]


async def test_typed_errors(client: Client[Any], store: Path, upload: Upload) -> None:
    buffer = io.BytesIO()
    canvas = Canvas(buffer)
    canvas.drawString(72, 720, "A quotation nobody has seen")
    canvas.save()
    unknown = await upload(buffer.getvalue(), 1)
    error = await failure(client, "extract_quotation", document_id=unknown)
    assert error["error_type"] == "unsupported_in_fake_mode"
    assert error["message"] == "free mode only knows the sample PDFs; use live mode"

    tampered = await upload(sample(FIRST), 1)
    [path] = store.glob(f"*/{FIRST['sha256']}.pdf")
    path.write_bytes(path.read_bytes() + b" ")
    error = await failure(client, "extract_quotation", document_id=tampered)
    assert error["error_type"] == "extraction_failed"
    path.unlink()
    error = await failure(client, "extract_quotation", document_id=tampered)
    assert error["error_type"] == "extraction_failed"

    error = await failure(client, "extract_quotation", document_id=str(uuid4()))
    assert error["error_type"] == "not_found"


async def test_list_documents(client: Client[Any], app_engine: AsyncEngine, upload: Upload) -> None:
    document_id = await upload(sample(FIRST), 1)
    async with AsyncSession(app_engine) as session:
        request_id = (await session.get_one(QuotationDocument, UUID(document_id))).request_id
    second = await upload(sample(MANIFEST[1]), 2, request_id)
    listed = await call(client, "list_documents", request_id=str(request_id))
    assert [row["document_id"] for row in listed["documents"]] == [document_id, second]
    assert listed["documents"][0] == {
        "document_id": document_id,
        "supplier_id": 1,
        "file_hash": FIRST["sha256"],
        "page_count": 1,
        "original_filename": "q.pdf",
    }
    assert await call(client, "list_documents", request_id=str(uuid4())) == {"documents": []}


async def test_one_audit_row_per_call(client: Client[Any], database: str, upload: Upload) -> None:
    before = len(await audit_rows(database, "documents"))
    document_id = await upload(sample(FIRST), 1)
    await call(client, "extract_quotation", document_id=document_id)
    await call(client, "extract_quotation", document_id=document_id)
    await failure(client, "extract_quotation", document_id=str(uuid4()))
    rows = (await audit_rows(database, "documents"))[before:]
    assert [(row["details"]["ok"], row["details"].get("cache_hit")) for row in rows] == [
        (True, False),
        (True, True),
        (False, None),
    ]


async def test_bearer_and_health(store: Path) -> None:
    await check_bearer_and_health(build_server(get_settings()))
