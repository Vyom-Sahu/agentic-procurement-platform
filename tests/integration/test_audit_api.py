import json
from collections.abc import AsyncIterator, Callable
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest
from conftest import draft, superuser_dsn, user_id
from starlette.formparsers import MultiPartParser

from procurement.audit.service import CHAINS

Auth = Callable[[str], dict[str, str]]
SMALL_PDF = b"%PDF- secret file content"


class ApiChain:
    """Reads the rows appended to the api chain since the fixture was created."""

    def __init__(self, connection: asyncpg.Connection, start: int) -> None:
        self._connection, self._start = connection, start

    async def rows(self) -> list[dict[str, Any]]:
        records = await self._connection.fetch(
            "SELECT actor_id, event_type, canonical FROM app.audit_log "
            "WHERE chain_id = 'api' AND chain_seq > $1 ORDER BY chain_seq",
            self._start,
        )
        return [
            {**dict(record), "details": json.loads(record["canonical"])["details"]}
            for record in records
        ]


@pytest.fixture
async def chain(database: str) -> AsyncIterator[ApiChain]:
    connection = await asyncpg.connect(superuser_dsn(database))
    start = await connection.fetchval(
        "SELECT coalesce(max(chain_seq), 0) FROM app.audit_log WHERE chain_id = 'api'"
    )
    yield ApiChain(connection, start)
    await connection.close()


async def test_a_change_is_attributed_and_the_handler_gets_the_whole_body(
    api: httpx.AsyncClient, chain: ApiChain, auth: Auth
) -> None:
    body = draft(description="d" * 3000)
    response = await api.post("/requests", json=body, headers=auth("requester"))
    assert response.status_code == 201
    assert response.json()["description"] == body["description"]
    [row] = await chain.rows()
    assert row["actor_id"] == str(user_id("requester"))
    details = row["details"]
    assert (details["method"], details["path"], details["status"]) == ("POST", "/requests", 201)
    assert details["principal"] == "requester@local"
    assert details["body"] == body


async def test_large_bodies_are_recorded_as_a_hash(
    api: httpx.AsyncClient, chain: ApiChain, auth: Auth
) -> None:
    body = draft(description="d" * 20_000)
    response = await api.post("/requests", json=body, headers=auth("requester"))
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "description"]
    [row] = await chain.rows()
    assert row["details"]["body"]["truncated"] is True
    assert len(row["details"]["body"]["sha256"]) == 64
    assert "d" * 100 not in row["canonical"]


async def test_reads_are_not_audited(api: httpx.AsyncClient, chain: ApiChain, auth: Auth) -> None:
    for _ in range(20):
        assert (await api.get("/requests", headers=auth("requester"))).status_code == 200
    assert (await api.get("/health")).json() == {"ok": True}
    assert (await api.get("/suppliers", headers=auth("requester"))).status_code == 200
    assert await chain.rows() == []


async def test_login_attempts_are_recorded_without_the_password(
    api: httpx.AsyncClient, chain: ApiChain
) -> None:
    form = {"username": "approver@local", "password": "wrong-pass-phrase"}
    assert (await api.post("/auth/token", data=form)).status_code == 401
    [row] = await chain.rows()
    assert row["actor_id"] == "anon"
    assert (row["details"]["status"], row["details"]["username"]) == (401, "approver@local")
    assert "wrong-pass-phrase" not in row["canonical"]
    assert "body" not in row["details"]


async def test_upload_rows_hold_the_size_but_no_content(
    api: httpx.AsyncClient, chain: ApiChain, auth: Auth
) -> None:
    created = await api.post("/requests", json=draft(), headers=auth("requester"))
    url = f"/requests/{created.json()['id']}/quotations"
    files = {"file": ("q.pdf", SMALL_PDF, "application/pdf")}
    response = await api.post(
        url, files=files, data={"supplier_id": "1"}, headers=auth("requester")
    )
    assert response.status_code == 422
    row = (await chain.rows())[-1]
    assert row["details"]["path"] == url
    assert row["details"]["body"]["content_length"] > len(SMALL_PDF)
    assert "secret file content" not in row["canonical"]


async def test_oversized_upload_is_refused_unparsed_and_still_audited(
    api: httpx.AsyncClient, chain: ApiChain, auth: Auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = await api.post("/requests", json=draft(), headers=auth("requester"))
    parsed: list[int] = []
    monkeypatch.setattr(MultiPartParser, "parse", lambda self: parsed.append(1))
    url = f"/requests/{created.json()['id']}/quotations"
    headers = {
        **auth("requester"),
        "Content-Length": str(50 * 1024 * 1024),
        "Content-Type": "multipart/form-data; boundary=x",
    }
    assert (await api.post(url, content=b"--x", headers=headers)).status_code == 413
    assert parsed == []
    refused = [row for row in await chain.rows() if row["details"]["status"] == 413]
    assert [row["details"]["path"] for row in refused] == [url]


async def test_admin_queries_are_audited_and_paged(
    api: httpx.AsyncClient, chain: ApiChain, auth: Auth
) -> None:
    for _ in range(3):
        await api.post("/requests", json=draft(), headers=auth("requester"))
    before = len(await chain.rows())
    params: dict[str, Any] = {
        "chain_id": "api",
        "actor_id": str(user_id("requester")),
        "event_type": "http_request",
        "since": "2020-01-01T00:00:00Z",
        "limit": 2,
    }
    first = (await api.get("/admin/audit", params=params, headers=auth("admin"))).json()
    assert len(await chain.rows()) == before + 1
    assert len(first["items"]) == 2
    params["before_id"] = first["next_before_id"]
    second = (await api.get("/admin/audit", params=params, headers=auth("admin"))).json()
    ids = [row["id"] for row in first["items"] + second["items"]]
    assert ids == sorted(set(ids), reverse=True)
    assert first["items"][0]["details"]["path"] == "/requests"


async def test_verify_reports_every_chain(api: httpx.AsyncClient, auth: Auth) -> None:
    await api.post("/requests", json=draft(), headers=auth("requester"))
    report = (await api.get("/admin/audit/verify", headers=auth("admin"))).json()
    assert set(report) == set(CHAINS)
    assert all(status["ok"] for status in report.values())
    assert report["api"]["length"] > 0


async def test_admin_endpoints_need_the_admin_scope(api: httpx.AsyncClient, auth: Auth) -> None:
    for path in ("/admin/audit", "/admin/audit/verify"):
        assert (await api.get(path)).status_code == 401
        for role in ("requester", "approver"):
            assert (await api.get(path, headers=auth(role))).status_code == 403


@pytest.mark.parametrize(
    ("extra", "recorded"),
    [
        (r'"\ud800"', {"x": "\\ud800"}),
        (r'"\u0000"', {"x": "\\x00"}),
        (r'{"\ud800": 1}', {"x": {"\\ud800": 1}}),
        ("[" * 3000 + "]" * 3000, {"too_deep": True}),
        ("[" * 40 + "]" * 40, {"too_deep": True}),
    ],
    ids=["surrogate", "nul", "surrogate-key", "very-deep", "deep"],
)
async def test_no_body_escapes_the_audit(
    api: httpx.AsyncClient, chain: ApiChain, auth: Auth, extra: str, recorded: dict[str, Any]
) -> None:
    content = json.dumps(draft())[:-1] + f', "x": {extra}}}'
    headers = {**auth("requester"), "content-type": "application/json"}
    response = await api.post("/requests", content=content, headers=headers)
    [row] = await chain.rows()
    assert row["details"]["status"] == response.status_code == 201
    assert recorded.items() <= row["details"]["body"].items()
    verified = (await api.get("/admin/audit/verify", headers=auth("admin"))).json()
    assert verified["api"]["ok"]


async def test_login_with_an_impossible_name_is_refused_and_recorded(
    api: httpx.AsyncClient, chain: ApiChain
) -> None:
    form = {"username": "a\x00b", "password": "wrong-pass-phrase"}
    assert (await api.post("/auth/token", data=form)).status_code == 401
    [row] = await chain.rows()
    assert row["details"]["username"] == "a\\x00b"


async def test_text_that_cannot_be_encoded_is_refused_and_recorded(
    api: httpx.AsyncClient, chain: ApiChain, auth: Auth
) -> None:
    headers = {**auth("requester"), "content-type": "application/json"}
    content = json.dumps(draft(title="a\ud800b"))
    response = await api.post("/requests", content=content, headers=headers)
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "title"]
    [row] = await chain.rows()
    assert row["details"]["body"]["title"] == "a\\ud800b"


@pytest.mark.parametrize("content_type", ["Application/JSON; charset=utf-8", "application/x+json"])
async def test_every_json_media_type_is_recorded_with_its_body(
    api: httpx.AsyncClient, chain: ApiChain, auth: Auth, content_type: str
) -> None:
    headers = {**auth("requester"), "content-type": content_type}
    body = draft()
    assert (await api.post("/requests", content=json.dumps(body), headers=headers)).is_success
    [row] = await chain.rows()
    assert row["details"]["body"] == body


@pytest.mark.parametrize(
    "path",
    [
        "/admin/audit?actor_id=%00",
        "/admin/audit?before_id=99999999999999999999999",
        "/admin/audit?since=0001-01-01T00:00:00%2B14:00",
        "/admin/audit?since=9999-12-31T23:59:59-14:00",
        "/suppliers?category=%00",
        f"/runs/{UUID(int=1)}/timeline?after_seq=99999999999999999999999",
    ],
)
async def test_filters_refuse_values_the_database_cannot_hold(
    api: httpx.AsyncClient, auth: Auth, path: str
) -> None:
    assert (await api.get(path, headers=auth("admin"))).status_code == 422
