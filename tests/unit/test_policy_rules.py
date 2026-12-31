import pytest

from procurement.config import get_settings
from procurement.policy.rules import evaluate_rules


@pytest.mark.parametrize(
    ("total", "budget", "expected"),
    [
        (499_999.99, 600_000, (False, False, 0.0, 0.0, False)),
        (500_000, 600_000, (True, False, 0.0, 0.0, True)),
        (274_232, 240_000, (False, True, 34_232.0, 14.26, True)),
        (240_000, 240_000, (False, False, 0.0, 0.0, False)),
        (600_000, 500_000, (True, True, 100_000.0, 20.0, True)),
    ],
)
def test_threshold_and_budget(
    total: float, budget: float, expected: tuple[bool, bool, float, float, bool]
) -> None:
    rules = evaluate_rules(total, budget, "laptops", [])
    assert (
        rules.threshold_required,
        rules.over_budget,
        rules.over_by_inr,
        rules.over_by_pct,
        rules.approval_required,
    ) == expected


def test_restricted_category_always_needs_approval(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESTRICTED_CATEGORIES", '["software"]')
    get_settings.cache_clear()
    assert evaluate_rules(1, 100, "software", []).approval_required
    assert not evaluate_rules(1, 100, "laptops", []).approval_required


@pytest.mark.parametrize(
    ("warning", "required"),
    [
        ("line_total_mismatch:LAP-BIZ-14", True),
        ("subtotal_mismatch:761000.00:766000.00", True),
        ("total_mismatch:1000000.00:100000.00", True),
        ("tax_missing", False),
        ("supplier_name_mismatch:'A' vs 'B'", False),
        ("qty_mismatch:quoted=8:requested=10", False),
    ],
)
def test_numbers_that_do_not_add_up_need_approval(warning: str, required: bool) -> None:
    rules = evaluate_rules(1, 100, "laptops", ["tax_missing", warning])
    assert (rules.arithmetic_mismatch, rules.approval_required) == (required, required)
