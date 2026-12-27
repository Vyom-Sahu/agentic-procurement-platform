"""Assembly of the procurement graph. This is the only place where nodes and edges are added."""

from collections.abc import Callable
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.store.base import BaseStore
from langgraph.types import RetryPolicy, default_retry_on  # type: ignore[attr-defined]

from procurement.config import get_settings
from procurement.orchestration.nodes.approval_gate import approval_gate
from procurement.orchestration.nodes.error_handler import error_handler
from procurement.orchestration.nodes.finalize import Finalizer
from procurement.orchestration.nodes.policy_check import policy_check
from procurement.orchestration.nodes.recommend import recommend
from procurement.orchestration.nodes.supervisor import PlanningError, intake, planner, router
from procurement.orchestration.nodes.workers.extraction import extraction
from procurement.orchestration.nodes.workers.inventory import inventory
from procurement.orchestration.nodes.workers.pricing import pricing
from procurement.orchestration.nodes.workers.supplier_intel import supplier_intel
from procurement.orchestration.state import ProcurementState, WorkerTaskState

Graph = CompiledStateGraph[ProcurementState, None, ProcurementState, ProcurementState]

WORKERS: dict[str, Callable[..., Any]] = {
    "extraction": extraction,
    "inventory": inventory,
    "supplier_intel": supplier_intel,
    "pricing": pricing,
}


def _retry_planner(error: Exception) -> bool:
    """An invalid plan has its own correction step and must not be retried as well."""
    return not isinstance(error, PlanningError) and default_retry_on(error)


def build_graph(
    checkpointer: BaseCheckpointSaver[Any], store: BaseStore, finalizer: Finalizer | None = None
) -> Graph:
    finalizer = finalizer or Finalizer.from_settings(get_settings())
    builder = StateGraph(ProcurementState)
    builder.add_node("intake", intake, retry_policy=RetryPolicy())
    builder.add_node(
        "planner", planner, retry_policy=RetryPolicy(max_attempts=3, retry_on=_retry_planner)
    )
    builder.add_node("router", router)
    for name, worker in WORKERS.items():
        builder.add_node(name, worker, input_schema=WorkerTaskState)
        builder.add_edge(name, "router")
    builder.add_node("policy_check", policy_check, retry_policy=RetryPolicy(max_attempts=3))
    builder.add_node("recommend", recommend, retry_policy=RetryPolicy(max_attempts=3))
    builder.add_node("approval_gate", approval_gate)
    builder.add_node("finalize", finalizer.finalize)
    builder.add_node("error_handler", error_handler)
    builder.add_edge(START, "intake")
    builder.add_edge("intake", "planner")
    builder.add_edge("finalize", END)
    builder.add_edge("error_handler", END)
    return builder.compile(checkpointer=checkpointer, store=store)
