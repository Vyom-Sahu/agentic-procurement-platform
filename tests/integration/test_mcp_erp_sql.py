import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import httpx
import pytest
from conftest import superuser_dsn
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from procurement.config import get_settings
from procurement.mcp_servers.common.http import http_app
from procurement.mcp_servers.erp_sql.guard import GuardRejection, guard
from procurement.mcp_servers.erp_sql.server import build_server

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}

REJECTED = {
    "WITH x AS (DELETE FROM erp.suppliers RETURNING *) SELECT * FROM x": "DELETE",
    "WITH x AS (UPDATE erp.suppliers SET name = 'x' RETURNING *) SELECT * FROM x": "UPDATE",
    "SELECT 1; SELECT 2": "exactly one statement",
    "SELECT 1; /* x */ DELETE FROM erp.suppliers": "exactly one statement",
    "SELECT * FROM app.users": "schema app",
    "SELECT * FROM users": "erp.users",
    "SELECT * FROM pg_catalog.pg_roles": "schema pg_catalog",
    "SELECT * FROM erp.suppliers WHERE id IN (SELECT 1 FROM app.users)": "schema app",
    "SELECT * FROM other.erp.suppliers": "cross-database",
    "SELECT pg_sleep(10)": "function pg_sleep",
    "SELECT query_to_xml('select * from app.users', true, true, '')": "function query_to_xml",
    "SELECT erp.pg_sleep(10)": "not allowed",
    "SELECT current_user": "not allowed",
    "SELECT * FROM generate_series(1, 1000000000)": "not allowed",
    "SELECT set_config('statement_timeout', '0', false)": "function set_config",
    "SELECT * INTO erp.tmp FROM erp.suppliers": "INTO",
    "SELECT * FROM erp.suppliers FOR UPDATE": "LOCK",
    "DROP TABLE erp.suppliers": "only SELECT",
    "EXPLAIN ANALYZE SELECT 1": "only SELECT",
    "SET statement_timeout = 0": "only SELECT",
    "": "exactly one statement",
    "SELECT FROM WHERE (": "cannot be parsed",
    # CTE names out of scope: Postgres would resolve these to the system catalog.
    "SELECT * FROM (WITH pg_roles AS (SELECT 1) SELECT * FROM pg_roles) a, pg_roles": "pg_roles",
    "WITH pg_roles AS (SELECT * FROM pg_roles) SELECT * FROM pg_roles": "erp.pg_roles",
}

ALLOWED = [
    "SELECT s.name, sum(o.qty * o.unit_price_inr) AS spend FROM erp.purchase_orders o "
    "JOIN erp.suppliers s ON s.id = o.supplier_id GROUP BY s.name ORDER BY spend DESC LIMIT 5",
    "SELECT count(*), avg(on_time_rate), stddev(defect_rate), "
    "percentile_cont(0.5) WITHIN GROUP (ORDER BY avg_delay_days) FROM erp.supplier_performance",
    "WITH low AS (SELECT sku FROM erp.inventory WHERE on_hand < reorder_point), "
    "named AS (SELECT p.name FROM low JOIN erp.products p ON p.sku = low.sku) SELECT * FROM named",
    "SELECT date_trunc('month', ordered_at) AS month, extract(year FROM ordered_at) AS year, "
    "to_char(ordered_at, 'YYYY-MM') AS label, age(now(), ordered_at) IS NOT NULL AS known, "
    "CASE WHEN qty > 10 OR qty < 2 THEN 'edge' ELSE 'normal' END AS size, "
    "round(CAST(unit_price_inr AS numeric), 2) AS price FROM erp.purchase_orders LIMIT 3",
    "SELECT upper(trim(name)), coalesce(nullif(country, ''), 'IN') FROM erp.suppliers "
    "WHERE 'laptops' = ANY(categories) AND EXISTS (SELECT 1 FROM erp.products) "
    "UNION SELECT lower(name), concat(category, '-', uom) FROM erp.products",
    "SELECT 1 -- ; DELETE FROM erp.suppliers",
    "SELECT id FROM erp.suppliers;",
]


@pytest.fixture
async def server(database: str) -> FastMCP:
    return build_server(get_settings())


@pytest.fixture
async def client(server: FastMCP) -> AsyncIterator[Client[Any]]:
    async with Client(server) as connected:
        yield connected


async def call(client: Client[Any], tool: str, **arguments: Any) -> dict[str, Any]:
    result = await client.call_tool(tool, arguments)
    payload: dict[str, Any] = json.loads(result.content[0].text)
    return payload


async def failure(client: Client[Any], tool: str, **arguments: Any) -> dict[str, Any]:
    with pytest.raises(ToolError) as caught:
        await client.call_tool(tool, arguments)
    payload: dict[str, Any] = json.loads(str(caught.value))
    return payload


@pytest.mark.parametrize(("sql", "reason"), REJECTED.items(), ids=lambda value: value[:50])
async def test_rejected_queries(client: Client[Any], sql: str, reason: str) -> None:
    error = await failure(client, "run_select", sql=sql)
    assert (error["error_type"], error["status"]) == ("guard_rejected", None)
    assert reason in error["message"]


@pytest.mark.parametrize("sql", ALLOWED, ids=lambda value: value[:50])
async def test_allowed_queries(client: Client[Any], sql: str) -> None:
    result = await call(client, "run_select", sql=sql)
    assert result["rowcount"] == len(result["rows"]) > 0
    assert result["truncated"] is False


def test_executed_text_is_generated_from_the_validated_tree() -> None:
    statement, cap = guard("SELECT 1 -- ; DELETE FROM erp.suppliers", max_rows=5)
    assert "DELETE" not in statement
    assert (statement, cap) == ("SELECT * FROM (SELECT 1) AS q LIMIT 6", 5)
    with pytest.raises(GuardRejection):
        guard("DELETE FROM erp.suppliers")


async def test_server_can_be_built_before_the_event_loop_runs(database: str) -> None:
    # As in main(): a worker thread has no event loop.
    server = await asyncio.to_thread(build_server, get_settings())
    async with Client(server) as client:
        assert (await call(client, "run_select", sql="SELECT 1 AS one"))["rows"] == [{"one": 1}]


async def test_row_limit(client: Client[Any]) -> None:
    sql = "SELECT a.id FROM erp.suppliers a, erp.products b"
    for requested, expected in ((1000, 200), (200, 200), (3, 3), (0, 1)):
        result = await call(client, "run_select", sql=sql, max_rows=requested)
        assert (len(result["rows"]), result["truncated"]) == (expected, True)


async def test_unknown_column_is_reported_for_a_redraft(client: Client[Any]) -> None:
    error = await failure(client, "run_select", sql="SELECT nope FROM erp.suppliers")
    assert error["error_type"] == "guard_rejected"
    assert "nope" in error["message"]


async def test_statement_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    # The role's own limit is 15 s (scripts/check_roles.sh); a shorter one keeps this test fast.
    dsn = get_settings().dsn("erp_readonly")
    monkeypatch.setenv("ERP_READONLY_DSN", f"{dsn}?statement_timeout=300")
    get_settings.cache_clear()
    tables = ", ".join(f"erp.purchase_orders {alias}" for alias in "abcd")
    async with Client(build_server(get_settings())) as client:
        error = await failure(client, "run_select", sql=f"SELECT count(*) FROM {tables}")
    assert error["error_type"] == "statement_timeout"


async def test_supplier_performance(client: Client[Any]) -> None:
    good, poor = [await call(client, "supplier_performance", supplier_id=i) for i in (1, 4)]
    assert good["supplier_name"] == "Zentavo Compute Pvt. Ltd."
    assert good["on_time_rate"] > 0.9 > poor["on_time_rate"]
    assert good["defect_rate"] < poor["defect_rate"]
    missing = await failure(client, "supplier_performance", supplier_id=999)
    assert missing["error_type"] == "not_found"


async def test_schema_card(client: Client[Any]) -> None:
    card = await call(client, "get_schema_card")
    tables = {table["name"]: table for table in card["tables"]}
    assert {"erp.suppliers", "erp.inventory", "erp.purchase_orders"} <= set(tables)
    assert "erp.quotation_extracts" not in tables
    assert "unit_price_inr double precision" in tables["erp.purchase_orders"]["columns"]
    assert all(len(table["sample_rows"]) == 3 for table in tables.values())
    assert any("REFERENCES erp.suppliers" in key for key in card["foreign_keys"])


async def test_card_built_before_seeding_is_not_cached(database: str) -> None:
    from procurement.mcp_servers.erp_sql.schema_card import SchemaCard

    owner = await asyncpg.connect(superuser_dsn(database))
    card = SchemaCard()
    pool = asyncpg.create_pool(superuser_dsn(database), min_size=1, max_size=2)
    async with pool:
        await owner.execute("CREATE TABLE erp.zz_unseeded (x int)")
        try:
            await card.get(pool)
            assert not card.cached
            await owner.execute("INSERT INTO erp.zz_unseeded VALUES (1)")
            seeded = await card.get(pool)
            assert card.cached
            assert seeded["tables"][-1]["sample_rows"] == [{"x": 1}]
        finally:
            await owner.execute("DROP TABLE erp.zz_unseeded")
            await owner.close()


async def test_every_call_is_audited(client: Client[Any], database: str) -> None:
    owner = await asyncpg.connect(superuser_dsn(database))
    query = "SELECT canonical FROM app.audit_log WHERE chain_id = 'erp-sql' ORDER BY chain_seq"
    before = len(await owner.fetch(query))
    await call(client, "run_select", sql="SELECT 1")
    await failure(client, "run_select", sql="SELECT * FROM app.users")
    await call(client, "get_schema_card")
    rows = [json.loads(row["canonical"]) for row in (await owner.fetch(query))[before:]]
    await owner.close()
    assert [(row["resource"], row["details"]["ok"]) for row in rows] == [
        ("run_select", True),
        ("run_select", False),
        ("get_schema_card", True),
    ]
    assert rows[0]["details"]["rowcount"] == 1
    assert len(rows[0]["details"]["sql_sha256"]) == 64
    assert rows[1]["details"]["error_type"] == "guard_rejected"


async def test_http_needs_the_bearer_token_except_for_health(server: FastMCP) -> None:
    app = http_app(server, "right-token")
    headers = {"Accept": "application/json, text/event-stream"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost", headers=headers
        ) as http,
    ):
        for wrong in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "right-token"}):
            assert (await http.post("/mcp", json=INITIALIZE, headers=wrong)).status_code == 401
        right = {"Authorization": "Bearer right-token"}
        assert (await http.post("/mcp", json=INITIALIZE, headers=right)).status_code == 200
        assert (await http.get("/health")).json() == {"ok": True}
        assert (await http.get("/health/")).status_code == 401
