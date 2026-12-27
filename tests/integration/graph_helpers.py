"""Inputs for running the graph directly, without the runner."""

from typing import Any
from uuid import UUID, uuid4

from conftest import request_view
from langchain_core.runnables import RunnableConfig

from procurement.orchestration.state import ProcurementState
from procurement.schemas.domain import PurchaseRequestView


def start_state(request: PurchaseRequestView | None = None) -> ProcurementState:
    request = request or request_view()
    return {
        "request_id": str(request.id),
        "request": request,
        "iteration_count": 0,
        "failure": None,
        "errors": [],
        "run_warnings": [],
    }


def run_config(scenario: str = "demo", run_id: UUID | None = None, **extra: Any) -> RunnableConfig:
    config: RunnableConfig = {
        "configurable": {"thread_id": str(run_id or uuid4())},
        "metadata": {"fake_scenario": scenario},
    }
    return {**config, **extra}  # type: ignore[typeddict-item]
