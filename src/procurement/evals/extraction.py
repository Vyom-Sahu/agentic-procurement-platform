"""Field-by-field comparison of an extracted quotation with what is printed on it."""

from collections import defaultdict
from collections.abc import Iterable, Mapping

from procurement.schemas.domain import ExtractedQuotation, LineItem

NUMERIC_TOLERANCE = 0.01
_TEXT_FIELDS = ("supplier_name_extracted", "currency", "payment_terms")
_AMOUNTS = ("subtotal", "tax", "total")
_ITEM_FIELDS = ("sku", "qty", "unit_price", "line_total")


def score_document(predicted: ExtractedQuotation, truth: ExtractedQuotation) -> dict[str, bool]:
    """Whether each field is right. Line items are matched by sku and named items.<sku>.<field>."""
    verdicts = {
        name: _same_text(getattr(predicted, name), getattr(truth, name)) for name in _TEXT_FIELDS
    }
    verdicts |= {
        name: _same_number(getattr(predicted, name), getattr(truth, name)) for name in _AMOUNTS
    }
    verdicts["delivery_days"] = predicted.delivery_days == truth.delivery_days
    verdicts["validity"] = predicted.validity == truth.validity

    found = {item.sku: item for item in predicted.items}
    expected = {item.sku: item for item in truth.items}
    for sku in expected.keys() | found.keys():
        # An invented line is as wrong as a missing one.
        for field in _ITEM_FIELDS:
            verdicts[f"items.{sku}.{field}"] = _same_item_field(
                found.get(sku), expected.get(sku), field
            )
    return dict(sorted(verdicts.items()))


def field_accuracy(documents: Iterable[Mapping[str, bool]]) -> dict[str, float]:
    """Share of right values per field, over all documents and line items."""
    verdicts: dict[str, list[bool]] = defaultdict(list)
    for document in documents:
        for name, correct in document.items():
            kind = f"items.{name.rsplit('.', 1)[1]}" if name.startswith("items.") else name
            verdicts[kind].append(correct)
    return {name: _share(values) for name, values in sorted(verdicts.items())}


def overall_accuracy(documents: Iterable[Mapping[str, bool]]) -> float:
    return _share([correct for document in documents for correct in document.values()])


def _share(verdicts: list[bool]) -> float:
    return sum(verdicts) / len(verdicts)


def _same_item_field(found: LineItem | None, expected: LineItem | None, field: str) -> bool:
    if found is None or expected is None:
        return False
    return field == "sku" or _same_number(getattr(found, field), getattr(expected, field))


def _same_number(left: float, right: float) -> bool:
    # Rounded, because a difference of exactly 0.01 is not exact in binary.
    return round(abs(left - right), 6) <= NUMERIC_TOLERANCE


def _same_text(left: str, right: str) -> bool:
    return _normalized(left) == _normalized(right)


def _normalized(value: str) -> str:
    """Ignore case, punctuation and spacing."""
    letters = "".join(char if char.isalnum() or char == "%" else " " for char in value.casefold())
    return " ".join(letters.split())
