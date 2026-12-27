"""What a user does with the platform, as calls to its HTTP API."""

import asyncio
import json
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import asyncpg
import httpx

from procurement.config import get_settings

SAMPLES = Path(__file__).resolve().parents[1] / "samples" / "quotations"
MANIFEST: list[dict[str, Any]] = json.loads((SAMPLES / "manifest.json").read_text())
POLL_INTERVAL_S = 0.5


class DemoFailure(Exception):
    """The platform did not do what the demo expects."""


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise DemoFailure(message)


def stored_order(run_id: str) -> tuple[str | None, int]:
    """The order id of the stored decision, and the number of order lines in the ERP."""

    async def query() -> tuple[str | None, int]:
        connection = await asyncpg.connect(get_settings().dsn("app"), timeout=5)
        try:
            order_id = await connection.fetchval(
                "SELECT po_id FROM app.procurement_decisions WHERE run_id = $1", run_id
            )
            lines = await connection.fetchval(
                "SELECT count(*) FROM erp.purchase_orders WHERE run_id = $1", run_id
            )
        finally:
            await connection.close()
        return order_id, lines

    return asyncio.run(query())


def expect_order(run_id: str) -> int:
    """Check that the run's decision and its purchase order exist; return the number of lines."""
    order_id, lines = stored_order(run_id)
    expect(order_id == f"PO-{run_id}", f"unexpected order in the decision: {order_id}")
    expect(lines > 0, "the ERP has no purchase order lines")
    return lines


def expect_intact_audit(admin: "User") -> list[str]:
    """Check every audit chain and return their names."""
    chains = admin.call("GET", "/admin/audit/verify")
    broken = [name for name, chain in chains.items() if not chain["ok"]]
    expect(not broken, f"broken audit chains: {broken}")
    return sorted(chains)


class User:
    """A signed-in user."""

    def __init__(self, base_url: str, name: str) -> None:
        self._http = httpx.Client(base_url=base_url, timeout=30)
        password = get_settings().demo_password.get_secret_value()
        form = {"username": f"{name}@local", "password": password}
        token = self.call("POST", "/auth/token", data=form)["access_token"]
        self._http.headers["Authorization"] = f"Bearer {token}"

    def call(self, method: str, url: str, **arguments: Any) -> Any:
        response = self._http.request(method, url, **arguments)
        expect(response.is_success, f"{method} {url}: {response.status_code} {response.text}")
        return response.json()

    def status_of(self, method: str, url: str, **arguments: Any) -> int:
        return self._http.request(method, url, **arguments).status_code

    def submit_request(
        self, quotation_set: str, *, title: str, budget_inr: float, scenario: str
    ) -> str:
        """Create a request for a set of sample quotations, attach them and submit it."""
        entries = [entry for entry in MANIFEST if entry["set"] == quotation_set]
        request = self.call(
            "POST",
            "/requests",
            json={
                "title": title,
                "category": quotation_set,
                "sku": entries[0]["requested_sku"],
                "quantity": entries[0]["requested_qty"],
                "needed_by": (date.today() + timedelta(days=60)).isoformat(),
                "budget_inr": budget_inr,
                "scenario": scenario,
            },
        )
        url = f"/requests/{request['id']}"
        for entry in entries:
            content = (SAMPLES / entry["filename"]).read_bytes()
            self.call(
                "POST",
                f"{url}/quotations",
                files={"file": (entry["filename"], content, "application/pdf")},
                data={"supplier_id": str(entry["supplier_id"])},
            )
        run_id: str = self.call("POST", f"{url}/submit")["run_id"]
        return run_id

    def wait_for_run(self, run_id: str, status: str, timeout_s: float = 120) -> dict[str, Any]:
        """Poll until the run has the status; fail at once when it ended differently."""
        deadline = time.monotonic() + timeout_s
        while True:
            run: dict[str, Any] = self.call("GET", f"/runs/{run_id}")
            if run["status"] == status:
                return run
            ended = run["status"] in ("completed", "failed")
            expect(not ended, f"run {run_id} is {run['status']} ({run['error']}), not {status}")
            expect(time.monotonic() < deadline, f"run {run_id} is still {run['status']}")
            time.sleep(POLL_INTERVAL_S)

    def open_approval(self, run_id: str) -> dict[str, Any] | None:
        """The run's entry in this user's approval queue."""
        queue = self.call("GET", "/approvals", params={"status": "open"})
        return next((entry for entry in queue if entry["run_id"] == run_id), None)

    def decide(self, approval_id: str, decision: str = "approve") -> None:
        self.call("POST", f"/approvals/{approval_id}/decision", json={"decision": decision})

    def timeline(self, run_id: str) -> list[dict[str, Any]]:
        """All events of a completed run, including the last one."""
        deadline = time.monotonic() + 10
        while True:
            events: list[dict[str, Any]] = []
            after: int | None = 0
            while after is not None:
                params = {"after_seq": after, "limit": 500}
                page = self.call("GET", f"/runs/{run_id}/timeline", params=params)
                events += page["items"]
                after = page["next_after_seq"]
            # The run's status is stored just before its last events.
            if events and events[-1]["payload"].get("status") == "completed":
                return events
            expect(time.monotonic() < deadline, f"the timeline of run {run_id} is incomplete")
            time.sleep(POLL_INTERVAL_S)
