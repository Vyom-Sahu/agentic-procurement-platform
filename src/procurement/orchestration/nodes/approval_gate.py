"""Pauses the run for a human decision when the rules require one."""

from typing import Literal

from langgraph.types import Command, interrupt

from procurement.money import format_inr
from procurement.orchestration.state import ProcurementState
from procurement.schemas.domain import ApprovalDecision, ApprovalRequest


def approval_gate(state: ProcurementState) -> Command[Literal["finalize"]]:
    if not state["recommendation"].approval_required:
        return Command(goto="finalize", update={"approval": None})
    answer = interrupt(approval_request(state).model_dump(mode="json"))
    return Command(goto="finalize", update={"approval": ApprovalDecision.model_validate(answer)})


def approval_request(state: ProcurementState) -> ApprovalRequest:
    recommendation, request = state["recommendation"], state["request"]
    supplier = next(
        row.supplier_name
        for row in state["comparison"].rows
        if row.document_id == recommendation.chosen_document_id
    )
    budget = (
        f"{format_inr(recommendation.over_by_inr)} ({recommendation.over_by_pct}%) over budget"
        if recommendation.over_budget
        else "within budget"
    )
    return ApprovalRequest(
        summary=f"{request.title}: {request.quantity} x {request.sku} from {supplier} for "
        f"{format_inr(recommendation.total_inr)}, {budget}",
        total_inr=recommendation.total_inr,
        budget_inr=recommendation.budget_inr,
        difference_inr=round(recommendation.total_inr - recommendation.budget_inr, 2),
        over_budget=recommendation.over_budget,
        over_by_inr=recommendation.over_by_inr,
        over_by_pct=recommendation.over_by_pct,
        comparison=state["comparison"],
        policy=state["policy"],
        recommendation=recommendation,
        data_gaps=recommendation.data_gaps,
        warnings=recommendation.warnings,
    )
