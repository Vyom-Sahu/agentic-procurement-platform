"""Domain contracts. Platform-computed amounts end in _inr; amounts read off a quotation keep
their printed names and are qualified by the quotation's currency."""

from datetime import date
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field, model_validator

DataGap = Literal[
    "performance", "recent_pos", "memory", "history_rag", "delivery_estimate", "inventory"
]


def _storable(value: str) -> str:
    if any(char == "\x00" or "\ud800" <= char <= "\udfff" for char in value):
        raise ValueError("the text contains characters that cannot be stored")
    return value


# Text typed by a user. Postgres cannot store NUL characters or lone surrogates.
PlainText = Annotated[str, AfterValidator(_storable)]


class LineItem(BaseModel):
    sku: Annotated[str, Field(max_length=100)]
    description: Annotated[str, Field(max_length=300)]
    qty: float
    unit_price: float
    line_total: float


class ExtractedQuotation(BaseModel):
    """Only what the model reads off the document."""

    supplier_name_extracted: Annotated[str, Field(max_length=200)]
    currency: Annotated[str, Field(max_length=20)] = "INR"
    items: Annotated[list[LineItem], Field(min_length=1, max_length=100)]
    subtotal: float
    tax: float = Field(
        0, description="sum of ALL tax lines printed on the document: CGST + SGST, or IGST"
    )
    total: float
    delivery_days: int | None = None
    payment_terms: Annotated[str, Field(max_length=200)] = ""
    validity: date | None = None
    notes: Annotated[str, Field(max_length=1000)] = ""


class Quotation(ExtractedQuotation):
    """An extracted quotation plus facts about this upload, recomputed on every call."""

    document_id: UUID
    file_hash: str
    supplier_id: int
    validation_warnings: list[str] = Field(default_factory=list)


class InventoryStatus(BaseModel):
    known: bool = True
    available: bool | None = None
    on_hand: int | None = None
    reorder_gap: int | None = None
    lead_time_days: int | None = None
    alternates: list[str] = Field(default_factory=list)


class SupplierProfile(BaseModel):
    supplier_id: int
    supplier_name: str
    on_time_rate: float | None = None
    defect_rate: float | None = None
    avg_delay_days: float | None = None
    orders_count: int | None = None
    recent_po_count: int | None = None
    recent_po_spend_inr: float | None = None
    delivery_estimate_days: int | None = None
    memory_citations: list[str] = Field(default_factory=list)
    memory_notes: list[str] = Field(default_factory=list)
    history_citations: list[str] = Field(default_factory=list)
    data_gaps: list[DataGap] = Field(default_factory=list)


class PriceRow(BaseModel):
    supplier_id: int
    supplier_name: str
    document_id: UUID
    matched_line_no: int
    sku_matched: bool
    quoted_qty: float
    requested_qty: float
    unit_price_inr: float
    comparable_total_inr: float
    landed_total_inr: float
    delivery_days: int | None
    performance_score: float
    score: float
    within_budget: bool
    warnings: list[str] = Field(default_factory=list)
    rationale: str = ""


class PriceComparison(BaseModel):
    rows: list[PriceRow]
    weights: dict[str, float]
    budget_inr: float


class PolicyFinding(BaseModel):
    code: str
    text: str
    citation_id: str


class PolicyCheck(BaseModel):
    approval_required: bool
    required_role: str | None = None
    findings: list[PolicyFinding] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    threshold_inr: float
    evaluated_total_inr: float
    budget_inr: float
    over_budget: bool
    over_by_inr: float
    over_by_pct: float
    policy_context_missing: bool = False


class Recommendation(BaseModel):
    chosen_supplier_id: int
    chosen_document_id: UUID
    alternatives: list[int] = Field(default_factory=list)
    total_inr: float
    budget_inr: float
    over_budget: bool
    over_by_inr: float
    over_by_pct: float
    approval_required: bool
    rationale: str
    risks: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    confidence: Annotated[float, Field(ge=0, le=1)]
    data_gaps: list[DataGap] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ApprovalRequest(BaseModel):
    """Everything the approver sees; stored as approvals.payload."""

    summary: str
    total_inr: float
    budget_inr: float
    difference_inr: float
    over_budget: bool
    over_by_inr: float
    over_by_pct: float
    comparison: PriceComparison
    policy: PolicyCheck
    recommendation: Recommendation
    data_gaps: list[DataGap] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ApprovalDecision(BaseModel):
    decision: Literal["approve", "reject"]
    comment: Annotated[PlainText, Field(max_length=2000)] | None = None

    @model_validator(mode="after")
    def _reject_needs_comment(self) -> Self:
        if self.decision == "reject" and not (self.comment or "").strip():
            raise ValueError("a rejection requires a comment")
        return self


class IntakeSummary(BaseModel):
    summary: Annotated[str, Field(max_length=1000)]
    requirements: list[str] = Field(default_factory=list)
    urgency: Literal["low", "normal", "high"] = "normal"


class PurchaseRequestView(BaseModel):
    id: UUID
    requester_id: UUID
    title: str
    description: str
    category: str
    sku: str
    quantity: int
    needed_by: date
    budget_inr: float
    quotation_count: int = 0
    scenario: str | None = None


class POLine(BaseModel):
    line_no: int
    sku: str
    qty: float
    unit_price_inr: float


class ProcurementDecision(BaseModel):
    run_id: UUID
    request_id: UUID
    outcome: Literal["approved", "rejected"]
    chosen_supplier_id: int
    lines: list[POLine]
    total_inr: float
    recommendation: Recommendation


class LLMUsage(BaseModel):
    model: str
    provider: str
    input_tokens: int
    output_tokens: int
    source: Literal["graph", "mcp:documents"]
    cache_hit: bool = False


class ToolErrorPayload(BaseModel):
    """JSON body of every isError tool result returned by the MCP servers."""

    error_type: str
    status: int | None = None
    message: str
