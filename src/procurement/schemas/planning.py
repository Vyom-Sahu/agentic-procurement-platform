"""Contracts between the planner, the router and the worker nodes."""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, computed_field

from procurement.schemas.domain import (
    InventoryStatus,
    LLMUsage,
    PriceComparison,
    Quotation,
    SupplierProfile,
)

AgentName = Literal["extraction", "inventory", "supplier_intel", "pricing"]
TaskId = Annotated[str, Field(pattern=r"^t\d+$")]


class TaskSpec(BaseModel):
    task_id: TaskId
    agent: AgentName
    params: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[TaskId] = Field(default_factory=list)


class AgentResult(BaseModel):
    task_id: TaskId
    agent: AgentName
    ok: bool
    output: list[Quotation] | InventoryStatus | list[SupplierProfile] | PriceComparison | None = (
        None
    )
    error: str | None = None
    citations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    usage: list[LLMUsage] = Field(default_factory=list)


class NodeError(BaseModel):
    node: str
    error_type: str
    message: str | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def reason(self) -> str:
        return f"{self.node}:{self.error_type}"
