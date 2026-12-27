import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import asyncpg
import httpx
import jwt
import pytest
from conftest import run_step, user_id
from fastapi import FastAPI

from procurement.api.container import build_container
from procurement.api.deps import require_scopes
from procurement.api.routers import auth as auth_router
from procurement.auth.protocol import Principal
from procurement.auth.rate_limit import LoginRateLimiter
from procurement.config import get_settings


@pytest.fixture
async def client(database: str) -> AsyncIterator[httpx.AsyncClient]:
    app = FastAPI()
    app.include_router(auth_router.router)

    @app.get("/probe")
    async def probe(principal: Annotated[Principal, require_scopes("approvals:decide")]) -> str:
        return principal.email

    app.state.container = build_container(get_settings())
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    await app.state.container.close()


async def login(
    client: httpx.AsyncClient, name: str, password: str | None = None
) -> httpx.Response:
    password = password or get_settings().demo_password.get_secret_value()
    form = {"username": f"{name}@local", "password": password}
    return await client.post("/auth/token", data=form)


def forge(key: str | None = None, **changes: Any) -> dict[str, str]:
    settings = get_settings()
    claims = {
        "sub": str(user_id("admin")),
        "email": "admin@local",
        "roles": ["admin"],
        "scopes": ["approvals:decide"],
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": datetime.now(UTC),
        "exp": datetime.now(UTC) + timedelta(minutes=5),
    }
    claims = {name: value for name, value in {**claims, **changes}.items() if value is not None}
    token = jwt.encode(claims, key or settings.require("jwt_secret"), algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


async def test_login_and_verify(client: httpx.AsyncClient) -> None:
    response = await login(client, "approver")
    assert response.status_code == 200
    body = response.json()
    assert (body["token_type"], body["expires_in"]) == ("bearer", 1800)
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    me = (await client.get("/auth/me", headers=headers)).json()
    assert me["user_id"] == str(user_id("approver"))
    assert set(me["scopes"]) == {"requests:write", "requests:read", "approvals:decide"}
    assert (await client.get("/probe", headers=headers)).json() == "approver@local"


async def test_wrong_credentials(client: httpx.AsyncClient) -> None:
    for name, password in (("approver", "wrong"), ("nobody", "wrong"), ("approver", "x" * 100)):
        response = await login(client, name, password)
        assert response.status_code == 401
        assert response.json() == {"detail": "wrong email or password"}


async def test_the_forged_token_helper_produces_valid_tokens(client: httpx.AsyncClient) -> None:
    assert (await client.get("/probe", headers=forge())).status_code == 200


@pytest.mark.parametrize(
    "arguments",
    [
        {"exp": datetime(2020, 1, 1, tzinfo=UTC)},
        {"aud": "another-api"},
        {"iss": "another-issuer"},
        {"key": "another-signing-value-0123456789abcdef"},
        {"exp": None},
        {"sub": "not-a-uuid"},
        {"roles": None},
    ],
    ids=["expired", "audience", "issuer", "signature", "no-expiry", "subject", "no-roles"],
)
async def test_invalid_tokens(client: httpx.AsyncClient, arguments: dict[str, Any]) -> None:
    assert (await client.get("/probe", headers=forge(**arguments))).status_code == 401


async def test_unsigned_token_is_rejected(client: httpx.AsyncClient) -> None:
    claims = jwt.decode(forge()["Authorization"][7:], options={"verify_signature": False})
    token = jwt.encode(claims, None, algorithm="none")
    response = await client.get("/probe", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


async def test_missing_token_and_missing_scope(client: httpx.AsyncClient, auth: Any) -> None:
    assert (await client.get("/probe")).status_code == 401
    assert (await client.get("/probe", headers=auth("requester"))).status_code == 403


async def test_eleventh_login_within_a_minute_is_limited(client: httpx.AsyncClient) -> None:
    attempts = await asyncio.gather(*(login(client, "nobody", "wrong") for _ in range(10)))
    assert {attempt.status_code for attempt in attempts} == {401}
    limited = await login(client, "approver")
    assert limited.status_code == 429
    assert 0 < int(limited.headers["Retry-After"]) <= 60


def test_limiter_window_expires_and_is_per_client() -> None:
    now = 0.0
    limiter = LoginRateLimiter(2, clock=lambda: now)
    assert [limiter.retry_after("a") for _ in range(3)] == [None, None, 60]
    assert limiter.retry_after("b") is None
    now = 60.0
    assert limiter.retry_after("a") is None


async def test_seeding_twice_keeps_exactly_four_users(database: str) -> None:
    run_step("scripts/seed_users.py")
    connection = await asyncpg.connect(get_settings().dsn("admin"))
    rows = await connection.fetch("SELECT email, roles FROM app.users WHERE email LIKE '%@local'")
    await connection.close()
    assert {row["email"]: row["roles"] for row in rows} == {
        "admin@local": ["admin"],
        "approver@local": ["approver"],
        "approver2@local": ["approver"],
        "requester@local": ["requester"],
    }
