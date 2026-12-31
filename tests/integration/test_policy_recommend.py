from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from conftest import superuser_dsn
from graph_helpers import run_config, start_state
from seed_erp import CHAIR_SKU
from servers import Servers

from procurement.config import get_settings
from procurement.orchestration.graph import build_graph
from procurement.orchestration.nodes import policy_check as policy_module
from procurement.orchestration.nodes.recommend import RecommendationDraft, compose, recommend
from procurement.orchestration.persistence import Persistence
from procurement.orchestration.state import ProcurementState
from procurement.schemas.domain import InventoryStatus, PurchaseRequestView
from samples import CHAIRS, LAPTOPS, changed_extraction, sample

Upload = Callable[..., Awaitable[str]]
StoreRequest = Callable[..., Awaitable[PurchaseRequestView]]
CHAIR_REQUEST = {"category": "office-chairs", "sku": CHAIR_SKU, "quantity": 20}


@pytest.fixture
def run(
    mcp_servers: Servers,
    persistence: Persistence,
    upload: Upload,
    store_request: StoreRequest,
    pending_run: Callable[..., Awaitable[UUID]],
) -> Callable[..., Awaitable[ProcurementState]]:
    async def invoke(
        entries: list[dict[str, Any]], scenario: str = "demo", **changes: Any
    ) -> ProcurementState:
        request = await store_request(**changes)
        for entry in entries:
            await upload(sample(entry), entry["supplier_id"], request.id)
        graph = build_graph(persistence.checkpointer, persistence.store)
        config = run_config(scenario, await pending_run(request))
        state = await graph.ainvoke(start_state(request), config)
        return state  # type: ignore[return-value]

    return invoke


async def test_large_order_needs_approval(run: Any, database: str) -> None:
    state = await run(LAPTOPS)
    policy, recommendation = state["policy"], state["recommendation"]
    assert (policy.approval_required, policy.required_role) == (True, "approver")
    assert (policy.over_budget, policy.evaluated_total_inr) == (False, 989430.0)
    assert "policy:approval-thresholds#1" in policy.citations
    connection = await asyncpg.connect(superuser_dsn(database))
    known = await connection.fetchval(
        "SELECT array_agg(d.doc_type || ':' || split_part(split_part(d.source_path, '/', 2), "
        "'.', 1) || '#' || c.ord) FROM rag.chunks c JOIN rag.documents d ON d.id = c.document_id"
    )
    await connection.close()
    assert set(policy.citations) <= set(known)

    assert recommendation.chosen_supplier_id == 1
    assert recommendation.chosen_document_id == state["comparison"].rows[0].document_id
    assert recommendation.alternatives == [2, 3, 4]
    assert recommendation.total_inr == 989430.0
    assert recommendation.approval_required
    assert recommendation.data_gaps == []
    assert "policy:approval-thresholds#1" in recommendation.citations
    assert any("subtotal_mismatch" in warning for warning in recommendation.warnings)


async def test_small_order_needs_no_approval(run: Any) -> None:
    state = await run(CHAIRS, "small-order", budget_inr=300000.0, **CHAIR_REQUEST)
    policy, recommendation = state["policy"], state["recommendation"]
    assert (policy.approval_required, policy.required_role) == (False, None)
    assert recommendation.approval_required is False
    assert recommendation.total_inr == 274232.0


async def test_restricted_category_needs_approval(
    run: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RESTRICTED_CATEGORIES", '["office-chairs"]')
    get_settings.cache_clear()
    state = await run(CHAIRS, "small-order", budget_inr=300000.0, **CHAIR_REQUEST)
    assert state["policy"].approval_required
    assert state["policy"].findings[0].code == "category_restricted"
    assert state["recommendation"].approval_required


async def test_misprinted_total_needs_approval(run: Any, database: str) -> None:
    async with changed_extraction(database, CHAIRS[0], total=100000.0):
        state = await run(CHAIRS[:1], "small-order", budget_inr=300000.0, **CHAIR_REQUEST)
    policy, recommendation = state["policy"], state["recommendation"]
    assert recommendation.total_inr == 100000.0
    assert (policy.over_budget, policy.required_role) == (False, "approver")
    assert [finding.code for finding in policy.findings][0] == "arithmetic_mismatch"
    assert recommendation.approval_required
    assert "arithmetic_mismatch" in recommendation.risks
    assert "__interrupt__" in state


async def test_a_lower_ranked_choice_with_wrong_numbers_needs_approval(run: Any) -> None:
    state = await run(CHAIRS, "small-order", budget_inr=300000.0, **CHAIR_REQUEST)
    assert not state["policy"].approval_required
    row = state["comparison"].rows[1]
    row.warnings.append("total_mismatch:200000.00:100000.00")
    draft = RecommendationDraft(
        chosen_supplier_id=row.supplier_id,
        alternatives=[],
        rationale="r",
        risks=[],
        citations=[],
        confidence=0.5,
    )
    assert compose(draft, state).approval_required


async def test_budget_rule_is_computed_whatever_the_model_says(run: Any) -> None:
    state = await run(CHAIRS, "over-budget", budget_inr=240000.0, **CHAIR_REQUEST)
    policy, recommendation = state["policy"], state["recommendation"]
    assert policy.approval_required
    assert (policy.over_budget, policy.over_by_inr, policy.over_by_pct) == (True, 34232.0, 14.26)
    assert policy.findings[0].code == "budget_exceeded"
    assert policy.findings[0].text == "over budget by INR 34,232.00 (14.26%)"
    assert policy.findings[0].citation_id == "computed:budget"
    assert (recommendation.over_budget, recommendation.over_by_inr) == (True, 34232.0)
    assert recommendation.approval_required
    assert "over_budget_choice" not in recommendation.risks


async def test_choosing_above_budget_despite_an_affordable_offer_is_a_risk(run: Any) -> None:
    state = await run(LAPTOPS, budget_inr=950000.0)
    recommendation = state["recommendation"]
    assert recommendation.chosen_supplier_id == 1
    assert recommendation.over_budget
    assert "over_budget_choice" in recommendation.risks


@pytest.mark.parametrize("mcp_servers", ["/delivery-estimates:503"], indirect=True)
async def test_data_gaps_are_separate_from_warnings(run: Any) -> None:
    state = await run(LAPTOPS[:1])
    recommendation = state["recommendation"]
    assert recommendation.data_gaps == ["delivery_estimate"]
    assert "data_gap:delivery_estimate" in recommendation.risks
    assert "attempts=3" in recommendation.warnings
    assert not any("attempts" in risk for risk in recommendation.risks)

    state["inventory"] = InventoryStatus(known=False)
    state["run_warnings"] = ["planner_fallback"]
    draft = RecommendationDraft(
        chosen_supplier_id=99,
        alternatives=[1, 98],
        rationale="r",
        risks=[],
        citations=["policy:invented#1"],
        confidence=7,
    )
    composed = compose(draft, state)
    assert composed.data_gaps == ["delivery_estimate", "inventory"]
    assert "planner_fallback" in composed.warnings
    assert (composed.chosen_supplier_id, composed.alternatives) == (1, [])
    assert "model_choice_replaced" in composed.risks
    assert (composed.citations, composed.confidence) == ([], 1.0)


async def test_no_policy_documents(run: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    class EmptyRetriever:
        async def hybrid_search(self, *args: Any, **kwargs: Any) -> list[Any]:
            return []

    monkeypatch.setattr(policy_module, "get_retriever", EmptyRetriever)
    state = await run(CHAIRS, "over-budget", budget_inr=240000.0, **CHAIR_REQUEST)
    policy = state["policy"]
    assert policy.policy_context_missing
    assert policy.citations == []
    assert [finding.citation_id for finding in policy.findings] == ["computed:budget"]
    assert "policy_context_missing" in state["recommendation"].risks
    assert state["recommendation"].citations == []


async def test_only_foreign_currency_quotations_end_in_a_refusal(run: Any, database: str) -> None:
    async with changed_extraction(database, LAPTOPS[0], currency="EUR"):
        state = await run(LAPTOPS[:1])
    assert state["failure"].reason == "policy_check:no_quotes"
    assert "recommendation" not in state
    assert state["run_warnings"][0].endswith(":excluded:currency_not_inr")


async def test_recommend_refuses_without_quotations() -> None:
    command = await recommend({**start_state(), "quotes": []}, {})
    assert command.goto == "error_handler"
    assert isinstance(command.update, dict)
    assert [error.reason for error in command.update["errors"]] == ["recommend:no_quotes"]
