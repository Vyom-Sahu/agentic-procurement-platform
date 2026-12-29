"""Pricing: ranks the quotations by computation. A model only words the rationale of each row.

score = price weight * (lowest comparable total / this total)
      + delivery weight * delivery fit (1 when it arrives by the needed-by date, less when later)
      + performance weight * (on-time rate * (1 - defect rate))
An unknown delivery time or performance counts as 0.5. Rows within the budget always come first.
"""

import json
from datetime import date
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, Field

from procurement.config import ScoringWeights, get_settings
from procurement.llm.factory import ExtractionError, structured
from procurement.orchestration.state import WorkerTaskState
from procurement.pricing.matching import LineMatch, comparable_total, match_requested_line
from procurement.schemas.domain import (
    PriceComparison,
    PriceRow,
    PurchaseRequestView,
    Quotation,
    SupplierProfile,
)
from procurement.schemas.planning import AgentResult

UNKNOWN = 0.5

RATIONALE_PROMPT = """\
You explain a finished ranking of supplier quotations to an approver. For every row write exactly
three short sentences: price against the others and the budget, delivery, and supplier reliability.
Use only the numbers given. Do not change or question the ranking."""


class RowRationale(BaseModel):
    supplier_id: int
    rationale: str = Field(description="three short sentences")


class Rationales(BaseModel):
    rows: list[RowRationale]


async def pricing(state: WorkerTaskState, config: RunnableConfig) -> dict[str, Any]:
    request = state["request"]
    candidates: list[tuple[Quotation, LineMatch]] = []
    excluded: list[str] = []
    for quote in state["quotes"]:
        match = match_requested_line(quote, request)
        if any(warning.startswith("currency_not_inr") for warning in quote.validation_warnings):
            excluded.append(f"quote:{quote.document_id}:excluded:currency_not_inr")
        elif match is None:
            excluded.append(f"quote:{quote.document_id}:excluded:no_line_items")
        else:
            candidates.append((quote, match))

    weights = get_settings().scoring_weights
    profiles = {profile.supplier_id: profile for profile in state.get("supplier_profiles", [])}
    rows = rank(candidates, request, profiles, weights)
    warnings = await _add_rationales(rows, request, config) if rows else []
    comparison = PriceComparison(
        rows=rows, weights=weights.model_dump(), budget_inr=request.budget_inr
    )
    task = state["task"]
    result = AgentResult(
        task_id=task.task_id,
        agent=task.agent,
        ok=True,
        output=comparison,
        citations=[str(row.document_id) for row in rows],
        warnings=warnings,
    )
    return {
        "task_results": {task.task_id: result},
        "comparison": comparison,
        "run_warnings": excluded,
    }


def rank(
    candidates: list[tuple[Quotation, LineMatch]],
    request: PurchaseRequestView,
    profiles: dict[int, SupplierProfile],
    weights: ScoringWeights,
) -> list[PriceRow]:
    totals = [comparable_total(quote, match.line, request.quantity) for quote, match in candidates]
    rows = [
        _row(quote, match, total, min(totals), request, profiles.get(quote.supplier_id), weights)
        for (quote, match), total in zip(candidates, totals, strict=True)
    ]
    return sorted(
        rows,
        key=lambda row: (
            not row.within_budget,
            -row.score,
            row.comparable_total_inr,
            str(row.document_id),
        ),
    )


def _row(
    quote: Quotation,
    match: LineMatch,
    total: float,
    lowest: float,
    request: PurchaseRequestView,
    profile: SupplierProfile | None,
    weights: ScoringWeights,
) -> PriceRow:
    days = quote.delivery_days
    if days is None and profile:
        days = profile.delivery_estimate_days
    performance = _performance(profile)
    score = (
        weights.price * (lowest / total if total > 0 else 0.0)
        + weights.delivery * _delivery_fit(days, request.needed_by)
        + weights.performance * performance
    )
    return PriceRow(
        supplier_id=quote.supplier_id,
        supplier_name=profile.supplier_name if profile else quote.supplier_name_extracted,
        document_id=quote.document_id,
        matched_line_no=match.line_no,
        sku_matched=match.sku_matched,
        quoted_qty=match.line.qty,
        requested_qty=request.quantity,
        unit_price_inr=match.line.unit_price,
        comparable_total_inr=total,
        landed_total_inr=total,
        delivery_days=days,
        performance_score=round(performance, 4),
        score=round(score, 4),
        within_budget=total <= request.budget_inr,
        warnings=[*match.warnings, *quote.validation_warnings],
    )


def _delivery_fit(days: int | None, needed_by: date) -> float:
    if days is None:
        return UNKNOWN
    available = (needed_by - date.today()).days
    if days <= available:
        return 1.0
    return max(0.0, available / days) if days > 0 else 0.0


def _performance(profile: SupplierProfile | None) -> float:
    if profile is None or profile.on_time_rate is None or profile.defect_rate is None:
        return UNKNOWN
    return profile.on_time_rate * (1 - profile.defect_rate)


async def _add_rationales(
    rows: list[PriceRow], request: PurchaseRequestView, config: RunnableConfig
) -> list[str]:
    """Fill in the rationale of each row; the ranking stands when the answer is unusable."""
    facts = {
        "budget_inr": request.budget_inr,
        "needed_by": request.needed_by.isoformat(),
        "ranking": [
            row.model_dump(
                mode="json",
                include={
                    "supplier_id",
                    "supplier_name",
                    "comparable_total_inr",
                    "within_budget",
                    "delivery_days",
                    "performance_score",
                    "score",
                },
            )
            for row in rows
        ],
    }
    messages = [
        SystemMessage(content=RATIONALE_PROMPT),
        HumanMessage(content=json.dumps(facts, ensure_ascii=False)),
    ]
    try:
        answer = await structured("fast", Rationales)(messages, config)
    except ExtractionError:
        return ["rationale_unavailable"]
    texts = {entry.supplier_id: entry.rationale for entry in answer.rows}
    for row in rows:
        row.rationale = texts.get(row.supplier_id, "")
    return []
