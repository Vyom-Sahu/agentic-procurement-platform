"""Reads of the simulated ERP master data needed by the API's input validation."""

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


class SupplierOption(BaseModel):
    id: int
    name: str


async def product_category(session: AsyncSession, sku: str) -> str | None:
    query = text("SELECT category FROM erp.products WHERE sku = :sku")
    category: str | None = await session.scalar(query, {"sku": sku})
    return category


async def active_supplier(session: AsyncSession, supplier_id: int) -> SupplierOption | None:
    query = text("SELECT id, name FROM erp.suppliers WHERE id = :id AND active")
    row = (await session.execute(query, {"id": supplier_id})).mappings().first()
    return SupplierOption.model_validate(dict(row)) if row else None


async def active_suppliers(session: AsyncSession, category: str | None) -> list[SupplierOption]:
    query = text(
        "SELECT id, name FROM erp.suppliers WHERE active "
        "AND (CAST(:category AS text) IS NULL OR :category = ANY(categories)) ORDER BY name"
    )
    rows = (await session.execute(query, {"category": category})).mappings()
    return [SupplierOption.model_validate(dict(row)) for row in rows]
