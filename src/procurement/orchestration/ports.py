"""Seams between the graph and the systems it writes to."""

from typing import Protocol

from procurement.schemas.domain import ProcurementDecision


class ProcurementWriter(Protocol):
    """Where approved orders go: the simulated ERP here, a real one in production."""

    async def draft_po(self, decision: ProcurementDecision) -> str:
        """Create the draft purchase order of a decision and return its id."""
        ...


def ns(*parts: object) -> tuple[str, ...]:
    """Build a store namespace. The LangGraph store accepts only string labels."""
    return tuple(str(part) for part in parts)
