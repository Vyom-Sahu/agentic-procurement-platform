"""The only node with side effects: order, decision record, memory and audit.

Not atomic, but every write is keyed by the run, so running it again after a crash completes the
missing parts and duplicates nothing.
"""

from typing import Any
from uuid import UUID

from langchain_core.runnables import RunnableConfig
from langgraph.store.base import BaseStore
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from procurement.adapters.erp_writer import LocalERPWriter
from procurement.audit.service import AuditEvent, AuditService
from procurement.config import Settings
from procurement.db.base import asyncpg_url
from procurement.db.models import ProcurementDecisionRecord
from procurement.money import format_inr
from procurement.orchestration.ports import ProcurementWriter, ns
from procurement.orchestration.state import ProcurementState
from procurement.pricing.matching import match_requested_line
from procurement.schemas.domain import POLine, ProcurementDecision

_KNOWN_SKUS = text("SELECT sku FROM erp.products WHERE sku = ANY(:skus)")


class Finalizer:
    def __init__(self, engine: AsyncEngine, audit: AuditService, writer: ProcurementWriter) -> None:
        self._engine = engine
        self._audit = audit
        self._writer = writer

    @classmethod
    def from_settings(cls, settings: Settings) -> "Finalizer":
        """Opens connections per write and holds none between runs."""

        def engine(role: str) -> AsyncEngine:
            url = asyncpg_url(settings.dsn(role))  # type: ignore[arg-type]
            return create_async_engine(url, poolclass=NullPool)

        app = engine("app")
        return cls(app, AuditService(engine("audit")), LocalERPWriter(app))

    async def finalize(
        self, state: ProcurementState, config: RunnableConfig, *, store: BaseStore
    ) -> dict[str, Any]:
        run_id = UUID(config["configurable"]["thread_id"])
        decision = await self._decision(run_id, state)
        order_id = None
        if decision.outcome == "approved":
            order_id = await self._writer.draft_po(decision)
        await self._record(decision, state, order_id)
        await self._remember(decision, state, store)

        await self._append(
            run_id, "decision", {"outcome": decision.outcome, "total_inr": decision.total_inr}
        )
        if order_id:
            await self._append(run_id, "po", {"order_id": order_id, "lines": len(decision.lines)})
        await self._append(run_id, "memory", {"supplier_id": decision.chosen_supplier_id})
        return {}

    async def _decision(self, run_id: UUID, state: ProcurementState) -> ProcurementDecision:
        approval, recommendation = state.get("approval"), state["recommendation"]
        rejected = approval is not None and approval.decision == "reject"
        return ProcurementDecision(
            run_id=run_id,
            request_id=state["request"].id,
            outcome="rejected" if rejected else "approved",
            chosen_supplier_id=recommendation.chosen_supplier_id,
            lines=[] if rejected else await self._order_lines(state),
            total_inr=recommendation.total_inr,
            recommendation=recommendation,
        )

    async def _order_lines(self, state: ProcurementState) -> list[POLine]:
        """The requested product first, then quoted accessories that the ERP knows."""
        request = state["request"]
        chosen = state["recommendation"].chosen_document_id
        quotation = next(quote for quote in state["quotes"] if quote.document_id == chosen)
        match = match_requested_line(quotation, request)
        if match is None:
            raise ValueError(f"quotation {chosen} has no line items")
        others = [
            item for number, item in enumerate(quotation.items, start=1) if number != match.line_no
        ]
        async with self._engine.connect() as connection:
            known = set(
                await connection.scalars(_KNOWN_SKUS, {"skus": [item.sku for item in others]})
            )
        lines = [(request.sku, float(request.quantity), match.line.unit_price)]
        lines += [(item.sku, item.qty, item.unit_price) for item in others if item.sku in known]
        return [
            POLine(line_no=number, sku=sku, qty=qty, unit_price_inr=price)
            for number, (sku, qty, price) in enumerate(lines, start=1)
        ]

    async def _record(
        self, decision: ProcurementDecision, state: ProcurementState, order_id: str | None
    ) -> None:
        approval = state.get("approval")
        values = {
            "request_id": decision.request_id,
            "recommendation": {
                **decision.recommendation.model_dump(mode="json"),
                "outcome": decision.outcome,
                "comment": approval.comment if approval else None,
            },
            "chosen_supplier_id": decision.chosen_supplier_id,
            "total_inr": decision.total_inr,
            "po_id": order_id,
        }
        async with self._engine.begin() as connection:
            await connection.execute(
                insert(ProcurementDecisionRecord)
                .values(run_id=decision.run_id, **values)
                .on_conflict_do_update(
                    index_elements=[ProcurementDecisionRecord.run_id], set_=values
                )
            )

    async def _remember(
        self, decision: ProcurementDecision, state: ProcurementState, store: BaseStore
    ) -> None:
        """Leave notes for later requests about the supplier and the requester."""
        request, approval = state["request"], state.get("approval")
        row = next(
            row
            for row in state["comparison"].rows
            if row.document_id == decision.recommendation.chosen_document_id
        )
        order = f"{request.quantity} x {request.sku}"
        outcome = f"{decision.outcome}: {order} from {row.supplier_name} for " + format_inr(
            decision.total_inr
        )
        details = f"quoted delivery {row.delivery_days} days, score {row.score}"
        comment = (
            f". Approver's comment: {approval.comment}" if approval and approval.comment else ""
        )
        key = str(decision.run_id)
        await store.aput(
            ns("supplier-notes", decision.chosen_supplier_id),
            key,
            {"text": f"{outcome}, {details}{comment}"},
        )
        await store.aput(
            ns("requester-prefs", request.requester_id),
            key,
            {
                "text": f"Requested {order} ({request.category}) with a budget of "
                f"{format_inr(request.budget_inr)}. Result: {outcome}{comment}"
            },
        )

    async def _append(self, run_id: UUID, event_type: str, details: dict[str, Any]) -> None:
        event = AuditEvent(
            actor_type="agent",
            actor_id="finalize",
            event_type=event_type,
            resource=str(run_id),
            details=details,
        )
        await self._audit.append_once("orchestrator", event)
