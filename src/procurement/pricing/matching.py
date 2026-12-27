"""Finds the quoted line that answers a request and makes quotations comparable."""

from dataclasses import dataclass

from procurement.schemas.domain import LineItem, PurchaseRequestView, Quotation


@dataclass(frozen=True)
class LineMatch:
    line: LineItem
    line_no: int
    sku_matched: bool
    warnings: list[str]


def match_requested_line(quotation: Quotation, request: PurchaseRequestView) -> LineMatch | None:
    """Return the line for the requested product, or None when the quotation has no lines.

    Suppliers often print their own part numbers. Without a matching sku the most expensive line is
    taken to be the requested product, and the approver is warned.
    """
    if not quotation.items:
        return None
    lines = list(enumerate(quotation.items, start=1))
    by_sku = [entry for entry in lines if entry[1].sku == request.sku]
    line_no, line = by_sku[0] if by_sku else max(lines, key=lambda entry: entry[1].line_total)
    warnings = [] if by_sku else [f"sku_not_matched:{request.sku}"]
    if line.qty != request.quantity:
        warnings.append(f"qty_mismatch:quoted={_plain(line.qty)}:requested={request.quantity}")
    return LineMatch(line, line_no, bool(by_sku), warnings)


def comparable_total(quotation: Quotation, line: LineItem, quantity: int) -> float:
    """Total including tax if the supplier delivered the requested quantity of the matched line.

    Equals the printed total when the quantities agree. The difference carries the quotation's own
    tax rate, so a short quotation cannot look cheaper than a complete one.
    """
    tax_factor = 1 + quotation.tax / quotation.subtotal if quotation.subtotal > 0 else 1.0
    difference = line.unit_price * quantity - line.line_total
    if line.qty == quantity:
        return quotation.total
    return round(quotation.total + difference * tax_factor, 2)


def _plain(value: float) -> str:
    return str(int(value)) if value.is_integer() else str(value)
