"""Steps a user takes through the HTTP API."""

import asyncio
from typing import Any

import httpx
from conftest import draft
from seed_erp import CHAIR_SKU

from samples import sample

Headers = dict[str, str]
SMALL_ORDER = {
    "category": "office-chairs",
    "sku": CHAIR_SKU,
    "quantity": 20,
    "budget_inr": 300000.0,
    "scenario": "small-order",
}


async def submit_request(
    api: httpx.AsyncClient, headers: Headers, entries: list[dict[str, Any]], **changes: Any
) -> str:
    """Create a request, upload quotations, submit it and return the run id."""
    created = await api.post("/requests", json=draft(**changes), headers=headers)
    assert created.status_code == 201, created.text
    url = f"/requests/{created.json()['id']}"
    for entry in entries:
        uploaded = await api.post(
            f"{url}/quotations",
            files={"file": ("quotation.pdf", sample(entry), "application/pdf")},
            data={"supplier_id": str(entry["supplier_id"])},
            headers=headers,
        )
        assert uploaded.status_code == 201, uploaded.text
    submitted = await api.post(f"{url}/submit", headers=headers)
    assert submitted.status_code == 202, submitted.text
    run_id: str = submitted.json()["run_id"]
    return run_id


async def wait_for_run(
    api: httpx.AsyncClient, headers: Headers, run_id: str, *statuses: str
) -> dict[str, Any]:
    """Poll a run until it has one of the statuses and return it."""
    async with asyncio.timeout(30):
        while True:
            response = await api.get(f"/runs/{run_id}", headers=headers)
            assert response.status_code == 200, response.text
            run: dict[str, Any] = response.json()
            if run["status"] in statuses:
                return run
            await asyncio.sleep(0.05)
