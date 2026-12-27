"""Checks of an extracted quotation. The findings are warnings for the approver, not errors."""

import unicodedata
from collections.abc import Iterator
from decimal import Decimal

from procurement.money import normalize_currency
from procurement.schemas.domain import ExtractedQuotation

TOLERANCE = Decimal("0.01")
_LEGAL_SUFFIXES = frozenset(
    ["inc", "llc", "ltd", "limited", "pvt", "private", "llp", "opc"]
    + ["gmbh", "corp", "corporation", "co", "plc", "sa", "ag", "bv"]
)


def normalize_company(name: str) -> str:
    """Reduce a company name to what identifies it: "Acme Tech Pvt. Ltd." becomes "acme tech"."""
    characters = (
        "" if char in ".'’" else " " if unicodedata.category(char)[0] in "PS" else char
        for char in name.casefold()
    )
    words = "".join(characters).split()
    while len(words) > 1 and words[-1] in _LEGAL_SUFFIXES:
        words.pop()
    return " ".join(words)


def validation_warnings(extracted: ExtractedQuotation, supplier_name: str) -> list[str]:
    """Compare the document with itself and with the supplier selected at upload."""
    return list(_warnings(extracted, supplier_name))


def _warnings(extracted: ExtractedQuotation, supplier_name: str) -> Iterator[str]:
    currency = normalize_currency(extracted.currency)
    if currency != "INR":
        yield f"currency_not_inr:{currency}"

    for item in extracted.items:
        if _differ(_exact(item.qty) * _exact(item.unit_price), _exact(item.line_total)):
            yield f"line_total_mismatch:{item.sku}"

    subtotal, tax, total = map(_exact, (extracted.subtotal, extracted.tax, extracted.total))
    lines = sum((_exact(item.line_total) for item in extracted.items), Decimal(0))
    if _differ(lines, subtotal):
        yield f"subtotal_mismatch:{lines:.2f}:{subtotal:.2f}"
    if tax == 0:
        yield "tax_missing"
    if _differ(subtotal + tax, total):
        yield f"total_mismatch:{subtotal + tax:.2f}:{total:.2f}"

    if normalize_company(extracted.supplier_name_extracted) != normalize_company(supplier_name):
        yield f"supplier_name_mismatch:'{extracted.supplier_name_extracted}' vs '{supplier_name}'"


def _exact(value: float) -> Decimal:
    """The printed decimal number, so that a difference of exactly one paisa is tolerated."""
    return Decimal(str(value))


def _differ(expected: Decimal, printed: Decimal) -> bool:
    return abs(expected - printed) > TOLERANCE
