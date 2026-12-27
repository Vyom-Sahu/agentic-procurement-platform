"""Draft purchase orders in the simulated ERP."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from procurement.schemas.domain import ProcurementDecision

# The id is derived from the run, so writing the same decision again changes nothing.
_INSERT_LINE = text("""
    INSERT INTO erp.purchase_orders
        (po_id, run_id, line_no, supplier_id, sku, qty, unit_price_inr, ordered_at, status)
    VALUES (:po_id, :run_id, :line_no, :supplier_id, :sku, :qty, :unit_price_inr,
            current_date, 'draft')
    ON CONFLICT (po_id) DO NOTHING
""")


class LocalERPWriter:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def draft_po(self, decision: ProcurementDecision) -> str:
        order_id = f"PO-{decision.run_id}"
        async with self._engine.begin() as connection:
            await connection.execute(
                _INSERT_LINE,
                [
                    {
                        "po_id": f"{order_id}-{line.line_no}",
                        "run_id": decision.run_id,
                        "supplier_id": decision.chosen_supplier_id,
                        **line.model_dump(),
                    }
                    for line in decision.lines
                ],
            )
        return order_id
