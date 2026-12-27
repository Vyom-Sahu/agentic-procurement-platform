"""When a purchase needs approval."""

from dataclasses import dataclass

from procurement.config import get_settings


@dataclass(frozen=True)
class RuleResult:
    threshold_required: bool
    over_budget: bool
    over_by_inr: float
    over_by_pct: float
    category_restricted: bool

    @property
    def approval_required(self) -> bool:
        return self.threshold_required or self.over_budget or self.category_restricted


def evaluate_rules(total_inr: float, budget_inr: float, category: str) -> RuleResult:
    settings = get_settings()
    over_by = round(max(0.0, total_inr - budget_inr), 2)
    return RuleResult(
        threshold_required=total_inr >= settings.approval_threshold_inr,
        over_budget=total_inr > budget_inr,
        over_by_inr=over_by,
        over_by_pct=round(100 * over_by / budget_inr, 2),
        category_restricted=category in settings.restricted_categories,
    )
