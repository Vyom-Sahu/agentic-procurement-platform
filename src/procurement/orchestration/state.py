"""Graph state: a TypedDict that carries the Pydantic domain models as values.

The runner's first input always contains iteration_count=0, failure=None, errors=[] and
run_warnings=[]. The channels quotes, inventory, supplier_profiles and comparison need no reducer
because a valid plan has at most one task per agent.
"""

import operator
from typing import Annotated, TypedDict

from procurement.schemas.domain import (
    ApprovalDecision,
    IntakeSummary,
    InventoryStatus,
    PolicyCheck,
    PriceComparison,
    PurchaseRequestView,
    Quotation,
    Recommendation,
    SupplierProfile,
)
from procurement.schemas.planning import AgentResult, NodeError, TaskSpec


class DuplicateTaskResult(Exception):
    """Two workers wrote a result for the same task."""


def merge_dict_reducer(
    left: dict[str, AgentResult], right: dict[str, AgentResult]
) -> dict[str, AgentResult]:
    if duplicates := left.keys() & right.keys():
        raise DuplicateTaskResult(f"duplicate results for tasks: {', '.join(sorted(duplicates))}")
    return left | right


class ProcurementState(TypedDict, total=False):
    request_id: str
    request: PurchaseRequestView
    intake: IntakeSummary
    plan: list[TaskSpec]
    task_results: Annotated[dict[str, AgentResult], merge_dict_reducer]
    quotes: list[Quotation]
    inventory: InventoryStatus
    supplier_profiles: list[SupplierProfile]
    comparison: PriceComparison
    policy: PolicyCheck
    recommendation: Recommendation
    approval: ApprovalDecision | None
    errors: Annotated[list[NodeError], operator.add]
    run_warnings: Annotated[list[str], operator.add]
    # Set only by error_handler; the runner turns it into the run status "failed".
    failure: NodeError | None
    iteration_count: int


# A Send target receives nothing but its Send argument: these state keys plus the task.
WORKER_STATE_KEYS = ("request", "intake", "quotes", "inventory", "supplier_profiles")


class WorkerTaskState(TypedDict, total=False):
    task: TaskSpec
    request: PurchaseRequestView
    intake: IntakeSummary
    quotes: list[Quotation]
    inventory: InventoryStatus
    supplier_profiles: list[SupplierProfile]
