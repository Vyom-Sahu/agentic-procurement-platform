"""Integration fixtures: a throwaway database in the compose postgres, built the same way as the
real one, so tests never leave runs, approvals or tampered audit rows in the demo database."""

import asyncio
import hashlib
import os
import subprocess
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_DNS, UUID, uuid4, uuid5

import asyncpg
import httpx
import pytest
from runner_harness import Harness
from seed_erp import LAPTOP_SKU
from seed_users import USERS
from servers import Servers, running_servers
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from procurement.api.container import Container, build_container
from procurement.api.main import create_app
from procurement.audit.service import AuditService
from procurement.auth.local import issue_token
from procurement.config import Settings, get_settings
from procurement.db.base import create_engine
from procurement.db.models import PurchaseRequest, QuotationDocument, Run
from procurement.ids import uuid7
from procurement.orchestration.persistence import Persistence, open_persistence
from procurement.quotations.storage import storage_path
from procurement.schemas.domain import ApprovalDecision, PurchaseRequestView

ROOT = Path(__file__).resolve().parents[2]


def superuser_dsn(database: str) -> str:
    settings = Settings()
    env = {**_dotenv(), **os.environ}
    user, password = env["POSTGRES_USER"], env["POSTGRES_PASSWORD"]
    return f"postgresql://{user}:{password}@localhost:{settings.postgres_port}/{database}"


def _dotenv() -> dict[str, str]:
    lines = (ROOT / ".env.example").read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))


async def _admin(database: str, *statements: str) -> None:
    connection = await asyncpg.connect(superuser_dsn(database))
    try:
        for statement in statements:
            await connection.execute(statement)
    finally:
        await connection.close()


def run_step(*command: str) -> None:
    result = subprocess.run(
        [sys.executable, *command], cwd=ROOT, capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise RuntimeError(f"{' '.join(command)} failed:\n{result.stdout}\n{result.stderr}")


@pytest.fixture(scope="session")
def database() -> Iterator[str]:
    name = f"procurement_test_{os.getpid()}"
    init = [
        (ROOT / "db/init" / f).read_text() for f in ("01_extension.sql", "03_schemas_grants.sql")
    ]
    try:
        asyncio.run(_admin("postgres", f"CREATE DATABASE {name}"))
    except OSError as error:
        pytest.fail(f"postgres is not reachable ({error}): docker compose up -d --wait postgres")
    previous = os.environ.get("POSTGRES_DB")
    os.environ["POSTGRES_DB"] = name
    get_settings.cache_clear()
    try:
        asyncio.run(_admin(name, *init))
        run_step("scripts/apply_erp_schema.py")
        run_step("scripts/apply_rag_schema.py")
        run_step("-m", "alembic", "upgrade", "head")
        run_step("scripts/setup_persistence.py")
        run_step("scripts/seed_erp.py")
        run_step("scripts/seed_users.py")
        run_step("-m", "procurement.rag.ingest")
        yield name
    finally:
        if previous is None:
            del os.environ["POSTGRES_DB"]
        else:
            os.environ["POSTGRES_DB"] = previous
        asyncio.run(_admin("postgres", f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


@pytest.fixture(autouse=True)
def _use_database(request: pytest.FixtureRequest) -> None:
    """Integration tests get the throwaway database unless marked no_database."""
    if request.node.get_closest_marker("no_database") is None:
        request.getfixturevalue("database")


@pytest.fixture
async def app_engine(database: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine("app")
    yield engine
    await engine.dispose()


@pytest.fixture
def auth() -> Callable[..., dict[str, str]]:
    """Return a bearer header for a seeded user, without spending a login attempt."""

    def header(name: str) -> dict[str, str]:
        email, _, roles = next(user for user in USERS if user[0] == f"{name}@local")
        token = issue_token(get_settings(), user_id=user_id(name), email=email, roles=roles)
        return {"Authorization": f"Bearer {token}"}

    return header


def user_id(name: str) -> UUID:
    return uuid5(NAMESPACE_DNS, f"{name}@local")


@pytest.fixture
def quotation_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "quotations"
    monkeypatch.setenv("QUOTATION_STORE_DIR", str(path))
    get_settings.cache_clear()
    return path


@pytest.fixture
def store_request(app_engine: AsyncEngine) -> Callable[..., Awaitable[PurchaseRequestView]]:
    """Insert a purchase request and return it as the graph sees it."""

    async def insert(**changes: Any) -> PurchaseRequestView:
        view = request_view(**changes)
        values = view.model_dump(exclude={"quotation_count"})
        async with AsyncSession(app_engine) as session, session.begin():
            session.add(PurchaseRequest(**values, status="submitted"))
        return view

    return insert


@pytest.fixture
def upload(
    app_engine: AsyncEngine,
    quotation_store: Path,
    store_request: Callable[..., Awaitable[PurchaseRequestView]],
) -> Callable[..., Awaitable[str]]:
    """Attach a file to a request (a new one by default) and return the document id."""

    async def add(content: bytes, supplier_id: int, request_id: UUID | None = None) -> str:
        request_id = request_id or (await store_request()).id
        file_hash = hashlib.sha256(content).hexdigest()
        document = QuotationDocument(
            id=uuid4(),
            request_id=request_id,
            supplier_id=supplier_id,
            original_filename="q.pdf",
            file_hash=file_hash,
            storage_path=storage_path(request_id, file_hash),
            size_bytes=len(content),
            page_count=1,
            uploaded_by=user_id("requester"),
        )
        identifier = str(document.id)
        async with AsyncSession(app_engine) as session, session.begin():
            session.add(document)
        path = quotation_store / storage_path(request_id, file_hash)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return identifier

    return add


@pytest.fixture
async def container(database: str, quotation_store: Path) -> AsyncIterator[Container]:
    services = build_container(get_settings())
    yield services
    await services.close()


class RecordingEngine:
    """Stands in for the run engine and remembers what it was asked to start."""

    def __init__(self) -> None:
        self.executed: list[UUID] = []
        self.resumed: list[tuple[UUID, ApprovalDecision]] = []

    def dispatch_execute(self, run_id: UUID) -> None:
        self.executed.append(run_id)

    def dispatch_resume(self, run_id: UUID, decision: ApprovalDecision) -> None:
        self.resumed.append((run_id, decision))


def draft(**changes: Any) -> dict[str, Any]:
    """A valid body for POST /requests."""
    return {
        "title": "Laptops for the new team",
        "description": "Ten business laptops",
        "category": "laptops",
        "sku": LAPTOP_SKU,
        "quantity": 10,
        "needed_by": (date.today() + timedelta(days=60)).isoformat(),
        "budget_inr": 1200000.5,
        **changes,
    }


@pytest.fixture
async def api(quotation_store: Path, no_unfinished_runs: None) -> AsyncIterator[httpx.AsyncClient]:
    """A client of the complete application, started through its lifespan."""
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        yield client


@pytest.fixture
async def mcp_servers(
    database: str,
    quotation_store: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> AsyncIterator[Servers]:
    """The real MCP servers. An indirect parameter sets the portal's failing endpoints."""
    async with running_servers(monkeypatch, getattr(request, "param", "")) as servers:
        yield servers


@pytest.fixture
async def persistence(database: str) -> AsyncIterator[Persistence]:
    """Checkpointer and store, with no notes from the runs of other tests."""
    await _admin(database, "DELETE FROM langgraph.store")
    async with open_persistence(get_settings()) as opened:
        yield opened


def request_view(**changes: Any) -> PurchaseRequestView:
    """A purchase request as the graph sees it."""
    values = {**draft(), "id": uuid4(), "requester_id": user_id("requester"), "quotation_count": 4}
    return PurchaseRequestView.model_validate({**values, **changes})


@pytest.fixture
async def no_cached_extractions(database: str) -> None:
    """Forget the quotations other tests had read, so that runs extract them for the first time."""
    await _admin(database, "DELETE FROM erp.quotation_extracts")


@pytest.fixture
async def audit(database: str) -> AsyncIterator[AuditService]:
    engine = create_engine("audit")
    yield AuditService(engine)
    await engine.dispose()


@pytest.fixture
def pending_run(
    app_engine: AsyncEngine, store_request: Callable[..., Awaitable[PurchaseRequestView]]
) -> Callable[..., Awaitable[UUID]]:
    """Insert a pending run, for a new request by default, and return its id."""

    async def insert(request: PurchaseRequestView | None = None) -> UUID:
        request = request or await store_request()
        run = Run(id=uuid7(), request_id=request.id, status="pending")
        run_id = run.id
        async with AsyncSession(app_engine) as session, session.begin():
            session.add(run)
        return run_id

    return insert


@pytest.fixture
def harness(app_engine: AsyncEngine, audit: AuditService, persistence: Persistence) -> Harness:
    return Harness(app_engine, audit, persistence)


@pytest.fixture
async def no_unfinished_runs(database: str) -> None:
    """Close the runs other tests left open, so that recovery finds only this test's runs."""
    await _admin(
        database,
        "UPDATE app.runs SET status = 'failed' "
        "WHERE status IN ('pending', 'running', 'awaiting_approval')",
    )
