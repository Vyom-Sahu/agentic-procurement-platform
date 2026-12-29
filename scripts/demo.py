"""The five pitch scenarios, driven through the API of the running stack.

A  a laptop order that needs approval           B  the same again, now with memory of A
C  the supplier portal is down                  D  a small order that exceeds its budget
E  an approver cannot approve their own request

With LLM_PROVIDER=anthropic the same scenarios run on the real model. Then only what the code
enforces is asserted; what the model decides is reported.
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from statistics import fmean
from typing import Any

import asyncpg
import httpx
from demo_client import MANIFEST, DemoFailure, User, expect, expect_intact_audit, expect_order

from procurement.config import get_settings
from procurement.evals.trajectory import check_trajectory, expected_waves
from procurement.money import format_inr
from procurement.orchestration.graph import build_graph
from procurement.orchestration.persistence import open_persistence
from procurement.schemas.domain import SupplierProfile

ROOT = Path(__file__).resolve().parents[1]
METRICS = ROOT / "evals" / "pitch_metrics.json"
LAPTOP_BUDGET_INR = 1_200_000
TIGHT_CHAIR_BUDGET_INR = 240_000
PORTAL_FAILURE = "/delivery-estimates:503"


@dataclass
class Outcome:
    """What one scenario did, for the summary."""

    name: str
    title: str
    run_id: str
    payload: dict[str, Any]
    run: dict[str, Any]
    events: list[dict[str, Any]]
    trajectory: str
    notes: list[str] = field(default_factory=list)

    @property
    def planned_supplier_intel(self) -> bool:
        return any(event["node"] == "supplier_intel" for event in self.events)


class Demo:
    def __init__(self) -> None:
        settings = get_settings()
        self.live = settings.llm_provider == "anthropic"
        self.requester = User(settings.api_base_url, "requester")
        self.approver = User(settings.api_base_url, "approver")
        self.second_approver = User(settings.api_base_url, "approver2")
        self.admin = User(settings.api_base_url, "admin")

    def run(self) -> list[Outcome]:
        first = self.approval_needed()
        outcomes = [
            first,
            self.remembers(first.run_id),
            self.portal_down(),
            self.over_budget(),
            self.separation_of_duties(),
        ]
        print(f"audit chains intact: {', '.join(expect_intact_audit(self.admin))}\n")
        return outcomes

    def approval_needed(self) -> Outcome:
        run_id, approval = self._pause(self.requester, "laptops", "demo", LAPTOP_BUDGET_INR)
        warnings = approval["payload"]["warnings"]
        flagged = self._document_with_wrong_sum(run_id)
        # The warning belongs to a supplier that does not win, so it is on the run, not on a price.
        found = any(entry.startswith(f"quote:{flagged}:subtotal_mismatch") for entry in warnings)
        expect(found or self.live, f"no arithmetic warning for document {flagged}: {warnings}")
        note = f"arithmetic_warning: {'found' if found else 'not found'}"
        return self._approve("A", "approval needed", "demo", run_id, approval, note)

    def remembers(self, earlier_run_id: str) -> Outcome:
        run_id, approval = self._pause(self.requester, "laptops", "demo-repeat", LAPTOP_BUDGET_INR)
        outcome = self._approve("B", "remembers A", "demo-repeat", run_id, approval)
        citations = [
            citation
            for profile in supplier_profiles(run_id)
            for citation in profile.memory_citations
            if citation.endswith(f"/{earlier_run_id}")
        ]
        self._expect_from_supplier_intel(outcome, bool(citations), "no memory entry of A is cited")
        outcome.notes += [f"memory_citation: {citation}" for citation in citations]
        return outcome

    def portal_down(self) -> Outcome:
        recreate_portal(PORTAL_FAILURE)
        try:
            run_id, approval = self._pause(
                self.requester, "laptops", "portal-down", LAPTOP_BUDGET_INR
            )
        finally:
            recreate_portal("")
        outcome = self._approve("C", "portal down", "portal-down", run_id, approval)
        attempts = {
            event["payload"]["attempt"]
            for event in outcome.events
            if event["event_type"] == "tool_called"
            and event["payload"]["tool"] == "get_delivery_estimate"
        }
        gaps = approval["payload"]["recommendation"]["data_gaps"]
        self._expect_from_supplier_intel(
            outcome, attempts == {1, 2, 3}, f"attempts for delivery estimates: {attempts}"
        )
        self._expect_from_supplier_intel(
            outcome, "delivery_estimate" in gaps, f"delivery_estimate is not a data gap: {gaps}"
        )
        outcome.notes += [f"data_gap:{gap}" for gap in gaps]
        outcome.notes.append(f"delivery estimate attempts: {len(attempts)}")
        return outcome

    def over_budget(self) -> Outcome:
        run_id, approval = self._pause(
            self.requester, "office-chairs", "over-budget", TIGHT_CHAIR_BUDGET_INR
        )
        payload = approval["payload"]
        threshold = payload["policy"]["threshold_inr"]
        codes = [finding["code"] for finding in payload["policy"]["findings"]]
        expect(payload["total_inr"] < threshold, "the order should stay below the threshold")
        expect("budget_exceeded" in codes, f"no budget_exceeded finding: {codes}")
        expect(payload["over_by_inr"] > 0, "the approval does not say by how much")
        note = f"budget_exceeded: by {format_inr(payload['over_by_inr'])}"
        return self._approve("D", "over budget", "over-budget", run_id, approval, note)

    def separation_of_duties(self) -> Outcome:
        run_id, approval = self._pause(
            self.approver, "laptops", "demo", LAPTOP_BUDGET_INR, decider=self.second_approver
        )
        expect(self.approver.open_approval(run_id) is None, "the requester sees their own approval")
        url = f"/approvals/{approval['id']}/decision"
        status = self.approver.status_of("POST", url, json={"decision": "approve"})
        expect(status == 403, f"deciding their own request answered {status}")
        note = "own decision refused: 403, approved by approver2"
        return self._approve(
            "E", "separation of duties", "demo", run_id, approval, note, self.second_approver
        )

    def _pause(
        self,
        owner: User,
        quotation_set: str,
        scenario: str,
        budget_inr: float,
        decider: User | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Submit a request, wait for its approval and return the run id with the approval."""
        decider = decider or self.approver
        run_id = owner.submit_request(
            quotation_set, title=f"Demo {scenario}", budget_inr=budget_inr, scenario=scenario
        )
        owner.wait_for_run(run_id, "awaiting_approval")
        entry = decider.open_approval(run_id)
        if entry is None:
            raise DemoFailure(f"run {run_id} is not in the approval queue")
        approval: dict[str, Any] = decider.call("GET", f"/approvals/{entry['id']}")
        expect(approval["payload"]["policy"]["approval_required"], "no approval was required")
        return run_id, approval

    def _approve(
        self,
        name: str,
        title: str,
        scenario: str,
        run_id: str,
        approval: dict[str, Any],
        note: str | None = None,
        decider: User | None = None,
    ) -> Outcome:
        (decider or self.approver).decide(approval["id"])
        run = self.admin.wait_for_run(run_id, "completed")
        expect_order(run_id)
        events = self.admin.timeline(run_id)
        result = check_trajectory(events, expected_waves(scenario))
        expect(result.ok or self.live, f"unexpected trajectory: {result}")
        verdict = "ok" if result.ok else f"differs at wave {result.first_mismatch}"
        print(f"scenario {name} ({title}): completed")
        notes = [note] if note else []
        return Outcome(name, title, run_id, approval["payload"], run, events, verdict, notes)

    def _expect_from_supplier_intel(self, outcome: Outcome, holds: bool, message: str) -> None:
        """The live model may plan without supplier research; then its results are only reported."""
        if holds:
            return
        expect(self.live and not outcome.planned_supplier_intel, message)
        outcome.notes.append(f"not checked, supplier research was not planned: {message}")

    def _document_with_wrong_sum(self, run_id: str) -> str:
        [flagged] = [entry["sha256"] for entry in MANIFEST if entry["has_arithmetic_error"]]
        request_id = self.requester.call("GET", f"/runs/{run_id}")["request_id"]
        documents = self.requester.call("GET", f"/requests/{request_id}/quotations")
        return next(entry["id"] for entry in documents if entry["file_hash"] == flagged)


def supplier_profiles(run_id: str) -> list[SupplierProfile]:
    """The profiles in the run's stored state, which the API does not expose."""

    async def read() -> list[SupplierProfile]:
        async with open_persistence(get_settings()) as persistence:
            graph = build_graph(persistence.checkpointer, persistence.store)
            state = await graph.aget_state({"configurable": {"thread_id": run_id}})
        profiles: list[SupplierProfile] = state.values.get("supplier_profiles", [])
        return profiles

    return asyncio.run(read())


def recreate_portal(failures: str) -> None:
    """Restart the simulated supplier portal with the given endpoints failing."""
    subprocess.run(
        ["docker", "compose", "up", "-d", "--wait", "--force-recreate", "supplier-portal"],
        cwd=ROOT,
        env={**os.environ, "PORTAL_FAIL_ENDPOINTS": failures},
        check=True,
        capture_output=True,
    )


def check_stack() -> None:
    """Fail early, and say what to do, when the stack is not running."""

    async def query() -> None:
        connection = await asyncpg.connect(get_settings().dsn("app"), timeout=5)
        await connection.close()

    try:
        asyncio.run(query())
        httpx.get(f"{get_settings().api_base_url}/health", timeout=5).raise_for_status()
    except (OSError, asyncpg.PostgresError, httpx.HTTPError) as error:
        raise DemoFailure(
            f"the stack is not ready ({type(error).__name__}). Start it with: make demo, "
            "or docker compose up -d --wait when it was set up before"
        ) from error


def check_live() -> None:
    settings = get_settings()
    if settings.llm_provider != "anthropic" or settings.anthropic_api_key is None:
        raise DemoFailure(
            "the live demo needs a paid key: set ANTHROPIC_API_KEY in .env, then run make demo-live"
        )
    if not settings.model_prices_usd_per_mtok:
        print("MODEL_PRICES_USD_PER_MTOK is not set, so costs will be reported as unknown")


def forget_live_extractions() -> None:
    """Make scenarios A and D genuine first requests. Simulated extractions are kept."""

    async def delete() -> None:
        connection = await asyncpg.connect(get_settings().dsn("admin"), timeout=5)
        try:
            await connection.execute(
                "DELETE FROM erp.quotation_extracts WHERE extractor = $1",
                get_settings().model_reasoning,
            )
        finally:
            await connection.close()

    asyncio.run(delete())


def cost(usage: dict[str, Any], live: bool) -> str:
    if not live:
        return "n/a (fake provider)"
    if usage["estimated_cost_usd"] is None:
        return "price not configured"
    rupees = usage["estimated_cost_inr"]
    return f"USD {usage['estimated_cost_usd']:.4f}" + (f" / {format_inr(rupees)}" if rupees else "")


def print_summary(outcomes: list[Outcome], live: bool) -> None:
    head = ["scenario", "status", "total", "budget", "approval", "LLM calls"]
    rows = [[*head, "tokens", "time s", "cost", "trajectory"]]
    for outcome in outcomes:
        usage = outcome.run["usage"]
        rows.append(
            [
                f"{outcome.name} {outcome.title}",
                outcome.run["status"],
                format_inr(outcome.payload["total_inr"]),
                format_inr(outcome.payload["budget_inr"]),
                "required" if outcome.payload["policy"]["approval_required"] else "not required",
                str(usage["llm_calls"]),
                str(usage["input_tokens"] + usage["output_tokens"]),
                f"{usage['wall_time_s']:.1f}",
                cost(usage, live),
                outcome.trajectory,
            ]
        )
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    for row in rows:
        cells = (cell.ljust(width) for cell, width in zip(row, widths, strict=True))
        print("  ".join(cells).rstrip())
    for outcome in outcomes:
        print(f"\nscenario {outcome.name}")
        for note in outcome.notes:
            print(f"  {note}")
        for row in outcome.payload["comparison"]["rows"]:
            for warning in row["warnings"]:
                print(f"  price warning, {row['supplier_name']}: {warning}")
        for warning in outcome.payload["warnings"]:
            print(f"  warning: {warning}")


def write_metrics(outcomes: list[Outcome]) -> None:
    """Store the figures of a live run for the pitch documents."""

    def mean_cost(kind: str) -> float | None:
        costs = [
            outcome.run["usage"]["estimated_cost_usd"]
            for outcome in outcomes
            if outcome.run["usage"]["request_kind"] == kind
        ]
        return None if not costs or None in costs else round(fmean(costs), 6)

    metrics = {
        "scenarios": {
            outcome.name: {
                "title": outcome.title,
                "trajectory": outcome.trajectory,
                **outcome.run["usage"],
            }
            for outcome in outcomes
        },
        "cost_per_first_request": mean_cost("first"),
        "cost_per_repeat_request": mean_cost("repeat"),
    }
    METRICS.parent.mkdir(exist_ok=True)
    METRICS.write_text(json.dumps(metrics, indent=2) + "\n")
    print(f"\nwrote {METRICS.relative_to(ROOT)}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the five pitch scenarios.")
    parser.add_argument("--check-live", action="store_true", help="only check the live settings")
    arguments = parser.parse_args()
    try:
        live = get_settings().llm_provider == "anthropic"
        if live or arguments.check_live:
            check_live()
        if arguments.check_live:
            return 0
        check_stack()
        if live:
            forget_live_extractions()
        outcomes = Demo().run()
        print_summary(outcomes, live)
        if live:
            write_metrics(outcomes)
    except (DemoFailure, httpx.HTTPError, OSError, subprocess.CalledProcessError) as error:
        print(f"demo failed: {error}", file=sys.stderr)
        return 1
    print("\ndemo passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
