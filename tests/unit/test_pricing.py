from datetime import date, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from langchain_core.runnables import RunnableConfig

from procurement.config import ScoringWeights
from procurement.orchestration.nodes.workers.pricing import pricing, rank
from procurement.orchestration.state import WorkerTaskState
from procurement.pricing.matching import comparable_total, match_requested_line
from procurement.schemas.domain import (
    LineItem,
    PriceRow,
    PurchaseRequestView,
    Quotation,
    SupplierProfile,
)
from procurement.schemas.planning import TaskSpec

CONFIG: RunnableConfig = {"metadata": {"langgraph_node": "pricing", "fake_scenario": "demo"}}


def request(**changes: Any) -> PurchaseRequestView:
    values = {
        "id": uuid4(),
        "requester_id": uuid4(),
        "title": "t",
        "description": "",
        "category": "laptops",
        "sku": "LAP",
        "quantity": 10,
        "needed_by": date.today() + timedelta(days=20),
        "budget_inr": 10_000.0,
        **changes,
    }
    return PurchaseRequestView.model_validate(values)


def quote(supplier_id: int = 1, *lines: tuple[str, float, float], **changes: Any) -> Quotation:
    lines = lines or (("LAP", 10, 100.0),)
    items = [
        LineItem(sku=sku, description="", qty=qty, unit_price=price, line_total=qty * price)
        for sku, qty, price in lines
    ]
    subtotal = sum(item.line_total for item in items)
    values = {
        "supplier_name_extracted": f"S{supplier_id}",
        "items": items,
        "subtotal": subtotal,
        "tax": subtotal * 0.18,
        "total": subtotal * 1.18,
        "delivery_days": 10,
        "document_id": UUID(int=supplier_id),
        "file_hash": "a" * 64,
        "supplier_id": supplier_id,
        **changes,
    }
    return Quotation.model_validate(values)


def profile(supplier_id: int, on_time: float, defects: float = 0.0) -> SupplierProfile:
    return SupplierProfile(
        supplier_id=supplier_id,
        supplier_name=f"Supplier {supplier_id}",
        on_time_rate=on_time,
        defect_rate=defects,
    )


def ranked(
    quotes: list[Quotation], view: PurchaseRequestView, *profiles: SupplierProfile
) -> list[PriceRow]:
    matches = [(q, m) for q in quotes if (m := match_requested_line(q, view))]
    return rank(matches, view, {p.supplier_id: p for p in profiles}, ScoringWeights())


def test_line_is_matched_by_sku_then_by_value() -> None:
    match = match_requested_line(quote(1, ("BAG", 10, 500.0), ("LAP", 10, 100.0)), request())
    assert match is not None
    assert (match.line_no, match.sku_matched, match.warnings) == (2, True, [])

    match = match_requested_line(quote(1, ("VENDOR-77", 10, 100.0)), request())
    assert match is not None
    assert (match.line_no, match.warnings) == (1, ["sku_not_matched:LAP"])

    match = match_requested_line(quote(1, ("X", 10, 5.0), ("Y", 10, 100.0)), request())
    assert match is not None
    assert (match.line_no, match.sku_matched) == (2, False)

    empty = quote().model_copy(update={"items": []})
    assert match_requested_line(empty, request()) is None


def test_short_quotation_is_scaled_up_with_its_own_tax_rate() -> None:
    short = quote(2, ("LAP", 5, 90.0))
    assert short.total == pytest.approx(531.0)
    # 531 + (90 * 10 - 450) * 1.18 = 1062
    assert comparable_total(short, short.items[0], 10) == 1062.0
    full = quote(1, ("LAP", 10, 85.0))

    rows = ranked([short, full], request(budget_inr=1010.0))
    assert [row.supplier_id for row in rows] == [1, 2]
    assert [row.within_budget for row in rows] == [True, False]
    assert rows[1].warnings == ["qty_mismatch:quoted=5:requested=10"]


def test_untaxed_quotation_without_subtotal_is_scaled_without_tax() -> None:
    odd = quote(1, ("LAP", 5, 100.0), subtotal=0, tax=0, total=500)
    assert comparable_total(odd, odd.items[0], 10) == 1000.0


def test_score_is_the_weighted_sum() -> None:
    cheap, late = quote(1), quote(2, ("LAP", 10, 200.0), delivery_days=40)
    rows = ranked([late, cheap], request(), profile(1, 0.9, 0.1), profile(2, 1.0))
    assert [row.supplier_id for row in rows] == [1, 2]
    assert rows[0].score == pytest.approx(0.5 + 0.25 + 0.25 * 0.81)
    assert rows[1].score == pytest.approx(0.5 * 0.5 + 0.25 * 20 / 40 + 0.25)


def test_delivery_today_after_the_needed_by_date_scores_no_delivery_points() -> None:
    late = request(needed_by=date.today() - timedelta(days=1))
    [row] = ranked([quote(1, delivery_days=0)], late)
    assert row.score == pytest.approx(0.5 + 0.25 * 0.5)


def test_within_budget_beats_a_better_score() -> None:
    better, cheaper = quote(1, ("LAP", 10, 105.0)), quote(2, ("LAP", 10, 100.0), delivery_days=90)
    rows = ranked([better, cheaper], request(budget_inr=1200.0), profile(1, 1.0), profile(2, 0.2))
    assert [row.supplier_id for row in rows] == [2, 1]
    assert rows[0].score < rows[1].score
    assert [row.within_budget for row in rows] == [True, False]


async def test_unusable_quotations_are_excluded() -> None:
    foreign = quote(1, validation_warnings=["currency_not_inr:EUR"])
    empty = quote(2).model_copy(update={"items": []})
    state: WorkerTaskState = {
        "task": TaskSpec(task_id="t4", agent="pricing"),
        "request": request(),
        "quotes": [foreign, empty, quote(3)],
    }
    update = await pricing(state, CONFIG)
    assert [row.supplier_id for row in update["comparison"].rows] == [3]
    assert update["run_warnings"] == [
        f"quote:{foreign.document_id}:excluded:currency_not_inr",
        f"quote:{empty.document_id}:excluded:no_line_items",
    ]

    update = await pricing({**state, "quotes": [foreign]}, CONFIG)
    assert update["comparison"].rows == []
    assert update["task_results"]["t4"].ok
