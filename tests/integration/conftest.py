"""Integration fixtures: a throwaway database in the compose postgres, built the same way as the
real one, so tests never leave runs, approvals or tampered audit rows in the demo database."""

import asyncio
import os
import subprocess
import sys
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_DNS, UUID, uuid5

import asyncpg
import httpx
import pytest
from seed_erp import LAPTOP_SKU
from seed_users import USERS
from servers import Servers, running_servers
from sqlalchemy.ext.asyncio import AsyncEngine

from procurement.api.container import Container, build_container
from procurement.api.main import create_app
from procurement.auth.local import issue_token
from procurement.config import Settings, get_settings
from procurement.db.base import create_engine
from procurement.orchestration.persistence import Persistence, open_persistence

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
async def container(
    database: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Container]:
    monkeypatch.setenv("QUOTATION_STORE_DIR", str(tmp_path / "quotations"))
    get_settings.cache_clear()
    services = build_container(get_settings())
    yield services
    await services.close()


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
async def api(
    database: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[httpx.AsyncClient]:
    """A client of the complete application, started through its lifespan."""
    monkeypatch.setenv("QUOTATION_STORE_DIR", str(tmp_path / "quotations"))
    get_settings.cache_clear()
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        yield client


@pytest.fixture
async def mcp_servers(
    database: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> AsyncIterator[Servers]:
    """The real MCP servers. An indirect parameter sets the portal's failing endpoints."""
    monkeypatch.setenv("QUOTATION_STORE_DIR", str(tmp_path / "quotations"))
    async with running_servers(monkeypatch, getattr(request, "param", "")) as servers:
        yield servers


@pytest.fixture
async def persistence(database: str) -> AsyncIterator[Persistence]:
    async with open_persistence(get_settings()) as opened:
        yield opened
