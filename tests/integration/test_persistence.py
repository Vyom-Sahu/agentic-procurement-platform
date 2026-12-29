import logging
from typing import Any
from uuid import uuid4

import pytest
from asyncpg.pgproto.pgproto import UUID as DriverUUID
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from procurement.api.main import create_app
from procurement.config import get_settings
from procurement.orchestration.persistence import open_persistence, serializer
from procurement.orchestration.ports import ns
from procurement.orchestration.state import ProcurementState
from procurement.schemas.domain import (
    DataGap,
    LineItem,
    PolicyCheck,
    PolicyFinding,
    Quotation,
    Recommendation,
    SupplierProfile,
)
from procurement.schemas.planning import AgentResult, NodeError, TaskSpec

DOCUMENT_ID = uuid4()
QUOTATION = Quotation(
    supplier_name_extracted="Zentavo Compute Pvt. Ltd.",
    items=[LineItem(sku="A", description="a", qty=2, unit_price=0.1, line_total=0.2)],
    subtotal=0.2,
    tax=0.036,
    total=0.236,
    validity="2027-12-31",  # type: ignore[arg-type]
    document_id=DOCUMENT_ID,
    file_hash="a" * 64,
    supplier_id=1,
    validation_warnings=["tax_missing"],
)
GAP: DataGap = "performance"
VALUES: dict[str, Any] = {
    "quotes": [QUOTATION],
    "plan": [TaskSpec(task_id="t1", agent="extraction", params={"focus": ["price"]})],
    "task_results": {
        "t1": AgentResult(task_id="t1", agent="extraction", ok=True, output=[QUOTATION]),
        "t2": AgentResult(
            task_id="t2",
            agent="supplier_intel",
            ok=True,
            output=[SupplierProfile(supplier_id=1, supplier_name="Z", data_gaps=[GAP])],
        ),
    },
    "policy": PolicyCheck(
        approval_required=True,
        findings=[PolicyFinding(code="threshold", text="t", citation_id="policy:x#1")],
        threshold_inr=500000,
        evaluated_total_inr=600000.5,
        budget_inr=700000,
        over_budget=False,
        over_by_inr=0,
        over_by_pct=0,
    ),
    "recommendation": Recommendation(
        chosen_supplier_id=1,
        chosen_document_id=DOCUMENT_ID,
        total_inr=600000.5,
        budget_inr=700000,
        over_budget=False,
        over_by_inr=0,
        over_by_pct=0,
        approval_required=True,
        rationale="cheapest",
        confidence=0.9,
        data_gaps=[GAP],
    ),
    "errors": [NodeError(node="router", error_type="loop_guard")],
}


def toy_graph(checkpointer: BaseCheckpointSaver[Any]) -> CompiledStateGraph[Any, Any, Any, Any]:
    builder = StateGraph(ProcurementState)
    builder.add_node("fill", lambda state: VALUES)
    builder.add_edge(START, "fill")
    builder.add_edge("fill", END)
    return builder.compile(checkpointer=checkpointer)


async def test_models_survive_a_new_saver_on_a_new_pool(caplog: pytest.LogCaptureFixture) -> None:
    config: RunnableConfig = {"configurable": {"thread_id": str(uuid4())}}
    with caplog.at_level(logging.WARNING, logger="langgraph"):
        async with open_persistence(get_settings()) as first:
            await toy_graph(first.checkpointer).ainvoke({"errors": []}, config)
        async with open_persistence(get_settings()) as second:
            state = (await toy_graph(second.checkpointer).aget_state(config)).values
    assert caplog.records == []
    for key, original in VALUES.items():
        assert state[key] == original
        assert type(state[key]) is type(original)
    assert isinstance(state["quotes"][0], Quotation)
    assert isinstance(state["plan"][0], TaskSpec)
    assert isinstance(state["task_results"]["t1"].output[0], Quotation)
    assert isinstance(state["task_results"]["t2"].output[0], SupplierProfile)
    assert isinstance(state["policy"], PolicyCheck)
    assert isinstance(state["recommendation"], Recommendation)


async def test_store_searches_by_meaning() -> None:
    settings = get_settings()
    assert settings.store_semantic is True
    namespace = ns("supplier-notes", uuid4())
    notes = {
        "delivery": "supplier Acme delivered early",
        "canteen": "the office canteen serves lunch at noon",
    }
    async with open_persistence(settings) as persistence:
        for key, note in notes.items():
            await persistence.store.aput(namespace, key, {"text": note})
        hits = await persistence.store.asearch(namespace, query="which supplier is fast")
        assert [hit.key for hit in hits] == ["delivery", "canteen"]
        assert hits[0].score is not None
        assert hits[1].score is not None
        assert hits[0].score > hits[1].score


async def test_startup_without_the_tables_says_what_to_run(
    database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    dsn = get_settings().dsn("langgraph")
    monkeypatch.setenv("LANGGRAPH_DSN", dsn.replace(f"/{database}?", "/postgres?"))
    get_settings.cache_clear()
    app = create_app()
    with pytest.raises(RuntimeError, match="make migrate"):
        async with app.router.lifespan_context(app):
            pass
    assert app.state.ready is False


async def test_driver_uuids_are_restored_without_a_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    original = DriverUUID(str(uuid4()))
    with caplog.at_level(logging.WARNING, logger="langgraph"):
        restored = serializer().loads_typed(serializer().dumps_typed(original))
    assert (restored, caplog.records) == (original, [])
