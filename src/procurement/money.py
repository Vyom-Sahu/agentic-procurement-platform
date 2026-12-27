"""Rupee formatting and currency normalization. Model cost is in US dollars and never uses this."""

from decimal import ROUND_HALF_UP, Decimal

_INR_SPELLINGS = {"rs", "rs.", "inr", "₹"}


def format_inr(amount: float) -> str:
    """Format an amount with Indian digit grouping, for example INR 12,34,567.00."""
    value = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sign = "-" if value < 0 else ""
    whole, fraction = f"{abs(value):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups: list[str] = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return f"INR {sign}{','.join([*groups, tail])}.{fraction}"


def normalize_currency(raw: str) -> str:
    """Map the rupee spellings to INR; any other currency is returned upper-cased."""
    cleaned = raw.strip()
    return "INR" if cleaned.casefold() in _INR_SPELLINGS else cleaned.upper()
