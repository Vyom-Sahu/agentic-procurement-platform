"""Inputs for running the graph directly, without the runner."""

from datetime import date, timedelta
from typing import Any
from uuid import uuid4

from conftest import user_id
from langchain_core.runnables import RunnableConfig
from seed_erp import LAPTOP_SKU

from procurement.orchestration.state import ProcurementState
from procurement.schemas.domain import PurchaseRequestView


def request_view(**changes: Any) -> PurchaseRequestView:
    values = {
        "id": uuid4(),
        "requester_id": user_id("requester"),
        "title": "Laptops for the new team",
        "description": "Ten business laptops",
        "category": "laptops",
        "sku": LAPTOP_SKU,
        "quantity": 10,
        "needed_by": date.today() + timedelta(days=60),
        "budget_inr": 1200000.0,
        "quotation_count": 4,
        **changes,
    }
    return PurchaseRequestView.model_validate(values)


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


def run_config(scenario: str = "demo", **extra: Any) -> RunnableConfig:
    config: RunnableConfig = {
        "configurable": {"thread_id": str(uuid4())},
        "metadata": {"fake_scenario": scenario},
    }
    return {**config, **extra}  # type: ignore[typeddict-item]
