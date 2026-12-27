"""Workers that return fixed empty results, until each agent is implemented."""

from typing import Any

from procurement.orchestration.state import WorkerTaskState
from procurement.schemas.domain import InventoryStatus, PriceComparison
from procurement.schemas.planning import AgentResult


def _update(state: WorkerTaskState, channel: str, output: Any) -> dict[str, Any]:
    task = state["task"]
    result = AgentResult(task_id=task.task_id, agent=task.agent, ok=True, output=output)
    return {"task_results": {task.task_id: result}, channel: output}


def extraction(state: WorkerTaskState) -> dict[str, Any]:
    return _update(state, "quotes", [])


def inventory(state: WorkerTaskState) -> dict[str, Any]:
    return _update(state, "inventory", InventoryStatus(known=False))


def supplier_intel(state: WorkerTaskState) -> dict[str, Any]:
    return _update(state, "supplier_profiles", [])


def pricing(state: WorkerTaskState) -> dict[str, Any]:
    budget = state["request"].budget_inr
    return _update(state, "comparison", PriceComparison(rows=[], weights={}, budget_inr=budget))
