"""When a purchase needs approval."""

from collections.abc import Iterable
from dataclasses import dataclass

from procurement.config import get_settings

# Warnings of a quotation whose own numbers contradict each other. Its printed total, which the
# other rules use, cannot be relied on, so a person has to look at it.
ARITHMETIC_WARNINGS = ("line_total_mismatch:", "subtotal_mismatch:", "total_mismatch:")


@dataclass(frozen=True)
class RuleResult:
    threshold_required: bool
    over_budget: bool
    over_by_inr: float
    over_by_pct: float
    category_restricted: bool
    arithmetic_mismatch: bool

    @property
    def approval_required(self) -> bool:
        return (
            self.threshold_required
            or self.over_budget
            or self.category_restricted
            or self.arithmetic_mismatch
        )


def evaluate_rules(
    total_inr: float, budget_inr: float, category: str, warnings: Iterable[str]
) -> RuleResult:
    """Apply the rules to one quotation; warnings are those of its comparison row."""
    settings = get_settings()
    over_by = round(max(0.0, total_inr - budget_inr), 2)
    return RuleResult(
        threshold_required=total_inr >= settings.approval_threshold_inr,
        over_budget=total_inr > budget_inr,
        over_by_inr=over_by,
        over_by_pct=round(100 * over_by / budget_inr, 2),
        category_restricted=category in settings.restricted_categories,
        arithmetic_mismatch=any(entry.startswith(ARITHMETIC_WARNINGS) for entry in warnings),
    )
