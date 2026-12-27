"""Supplier intelligence: a profile of every supplier that sent a quotation.

Each source may fail on its own. A failed source becomes a data gap that the approver sees, and the
task still succeeds.
"""

import asyncio
from dataclasses import dataclass, field
from typing import Any

import psycopg
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.store.base import BaseStore

from procurement.orchestration.nodes.workers.common import error_type, tools_by_name
from procurement.orchestration.ports import ns
from procurement.orchestration.state import WorkerTaskState
from procurement.rag.retriever import RetrievalError, get_retriever
from procurement.schemas.domain import DataGap, PurchaseRequestView, SupplierProfile
from procurement.schemas.planning import AgentResult
from procurement.tools.mcp_client import invoke_with_retry
from procurement.tools.sanitize import strip_control

NOTES_PER_SUPPLIER = 3
MAX_NOTE_CHARS = 500


@dataclass
class _Findings:
    """What the sources returned about one supplier, and which of them failed."""

    fields: dict[str, Any] = field(default_factory=dict)
    gaps: list[DataGap] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


async def supplier_intel(
    state: WorkerTaskState, config: RunnableConfig, *, store: BaseStore
) -> dict[str, Any]:
    tools = await tools_by_name("supplier_intel")
    # The names come from the uploaded quotations, never from the plan.
    suppliers = {
        quote.supplier_id: strip_control(quote.supplier_name_extracted) for quote in state["quotes"]
    }
    results = await asyncio.gather(
        *(
            _profile(supplier_id, name, state["request"], tools, store, config)
            for supplier_id, name in suppliers.items()
        )
    )
    profiles = [profile for profile, _ in results]
    task = state["task"]
    result = AgentResult(
        task_id=task.task_id,
        agent=task.agent,
        ok=True,
        output=profiles,
        citations=[
            citation
            for profile in profiles
            for citation in (*profile.memory_citations, *profile.history_citations)
        ],
        warnings=[warning for _, warnings in results for warning in warnings],
    )
    return {"task_results": {task.task_id: result}, "supplier_profiles": profiles}


async def _profile(
    supplier_id: int,
    quoted_name: str,
    request: PurchaseRequestView,
    tools: dict[str, BaseTool],
    store: BaseStore,
    config: RunnableConfig,
) -> tuple[SupplierProfile, list[str]]:
    found = _Findings()

    async def ask(gap: DataGap, tool: str, args: dict[str, Any]) -> Any:
        """Call a tool; return its payload, or None after recording the gap."""
        outcome = await invoke_with_retry(tools[tool], args, config)
        if outcome.value is not None and isinstance(outcome.value.payload, dict):
            return outcome.value.payload
        reason = error_type(outcome) if outcome.value is None else "malformed_result"
        found.gaps.append(gap)
        found.warnings += [
            f"supplier:{supplier_id}:{gap}_unavailable:{reason}",
            f"attempts={outcome.attempts}",
        ]
        return None

    performance = await ask("performance", "supplier_performance", {"supplier_id": supplier_id})
    name = quoted_name
    if performance:
        name = performance["supplier_name"]
        measures = ("on_time_rate", "defect_rate", "avg_delay_days", "orders_count")
        found.fields |= {key: performance[key] for key in measures}

    orders = await ask("recent_pos", "run_select", {"sql": _recent_orders_sql(supplier_id)})
    if orders:
        found.fields |= orders["rows"][0]

    estimate = await ask(
        "delivery_estimate",
        "get_delivery_estimate",
        {"supplier_id": supplier_id, "sku": request.sku},
    )
    if estimate:
        found.fields["delivery_estimate_days"] = estimate["days"]

    await _add_memory(found, supplier_id, request, store)
    await _add_history(found, supplier_id, name)
    profile = SupplierProfile(
        supplier_id=supplier_id, supplier_name=name, data_gaps=found.gaps, **found.fields
    )
    return profile, found.warnings


def _recent_orders_sql(supplier_id: int) -> str:
    return (
        "SELECT count(*) AS recent_po_count, "
        "coalesce(sum(qty * unit_price_inr), 0) AS recent_po_spend_inr "
        f"FROM erp.purchase_orders WHERE supplier_id = {int(supplier_id)} "
        "AND ordered_at >= current_date - 365"
    )


async def _add_memory(
    found: _Findings, supplier_id: int, request: PurchaseRequestView, store: BaseStore
) -> None:
    namespace = ns("supplier-notes", supplier_id)
    try:
        # Without a query the store returns the newest note, which similar older ones may crowd out.
        newest = await store.asearch(namespace, limit=1)
        similar = await store.asearch(
            namespace, query=f"{request.category} {request.title}", limit=NOTES_PER_SUPPLIER
        )
    except (psycopg.Error, OSError) as error:
        found.gaps.append("memory")
        found.warnings.append(f"supplier:{supplier_id}:memory_unavailable:{type(error).__name__}")
        return
    notes = list({note.key: note for note in (*newest, *similar)}.values())[:NOTES_PER_SUPPLIER]
    found.fields["memory_citations"] = [
        f"memory:{'/'.join((*note.namespace, note.key))}" for note in notes
    ]
    found.fields["memory_notes"] = [
        strip_control(str(note.value.get("text", "")))[:MAX_NOTE_CHARS] for note in notes
    ]


async def _add_history(found: _Findings, supplier_id: int, name: str) -> None:
    query = f"{name} delivery performance and quality"
    try:
        chunks = await get_retriever().hybrid_search(query, doc_type="history")
    except RetrievalError as error:
        found.gaps.append("history_rag")
        found.warnings.append(f"supplier:{supplier_id}:history_rag_unavailable:{error}")
        return
    # Similar documents about other suppliers rank high as well; they say nothing about this one.
    found.fields["history_citations"] = [
        chunk.citation_id for chunk in chunks if chunk.doc_title.startswith(name)
    ]
