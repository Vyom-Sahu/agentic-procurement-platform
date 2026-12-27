import json

import httpx
import pytest
from fastapi import FastAPI
from seed_erp import CHAIR_SKU, LAPTOP_SKU, PRODUCTS, SUPPLIERS

from procurement.enterprise.supplier_portal.app import DATA_FILE, create_app

ESTIMATE = f"/delivery-estimates?supplier_id=1&sku={LAPTOP_SKU}"


def client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://portal")


def test_data_is_aligned_with_the_erp_seed() -> None:
    data = json.loads(DATA_FILE.read_text())
    sold = {
        str(supplier.id): {item[0] for name in supplier.categories for item in PRODUCTS[name]}
        for supplier in SUPPLIERS
        if supplier.active
    }
    catalog = {key: {row["sku"] for row in rows} for key, rows in data["catalog"].items()}
    assert catalog == sold
    assert {key: set(rows) for key, rows in data["delivery_estimates"].items()} == sold


async def test_endpoints_without_injection() -> None:
    async with client(create_app("")) as portal:
        catalog = (await portal.get("/suppliers/1/catalog")).json()
        assert {"sku", "price_inr", "moq", "stock"} == set(catalog[0])
        for supplier_id in range(1, 9):
            sku = LAPTOP_SKU if supplier_id <= 4 else CHAIR_SKU
            params = {"supplier_id": supplier_id, "sku": sku}
            estimate = (await portal.get("/delivery-estimates", params=params)).json()
            assert estimate["days"] > 0
            assert 0 < estimate["confidence"] <= 1
        assert (await portal.get("/quotes/RFQ-0002/status")).json()["status"] == "quoted"
        body = {"supplier_id": 1, "sku": LAPTOP_SKU, "quantity": 5}
        created = await portal.post("/rfq", json=body)
        assert created.status_code == 201
        ref = created.json()["ref"]
        assert (await portal.get(f"/quotes/{ref}/status")).json()["status"] == "received"
        for unknown in ("/suppliers/99/catalog", "/quotes/none/status"):
            assert (await portal.get(unknown)).status_code == 404


async def test_header_injection() -> None:
    async with client(create_app("", timeout_delay_s=0)) as portal:
        failed = await portal.get(ESTIMATE, headers={"X-Inject-Fail": "503"})
        assert failed.status_code == 503
        timed_out = await portal.get(ESTIMATE, headers={"X-Inject-Fail": "timeout"})
        assert timed_out.status_code == 504
        malformed = await portal.get(ESTIMATE, headers={"X-Inject-Fail": "malformed"})
        with pytest.raises(json.JSONDecodeError):
            malformed.json()
        assert (await portal.get(ESTIMATE)).status_code == 200


async def test_environment_injection_hits_only_its_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PORTAL_FAIL_ENDPOINTS", "/delivery-estimates:503,/health:503")
    async with client(create_app()) as portal:
        assert (await portal.get(ESTIMATE)).status_code == 503
        assert (await portal.get("/suppliers/1/catalog")).status_code == 200
        health = await portal.get("/health", headers={"X-Inject-Fail": "503"})
        assert (health.status_code, health.json()) == (200, {"ok": True})


@pytest.mark.parametrize("raw", ["/x:500", "delivery:503", "/x"])
def test_invalid_configuration_is_rejected(raw: str) -> None:
    with pytest.raises(ValueError, match="PORTAL_FAIL_ENDPOINTS"):
        create_app(raw)
