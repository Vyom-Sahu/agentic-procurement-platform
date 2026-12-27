"""Procurement policy texts written to data/policies/ by generate_sample_docs.py."""

from seed_erp import SUPPLIERS

from procurement.config import get_settings
from procurement.money import format_inr


def policies() -> dict[str, str]:
    """Return file name -> markdown. The threshold comes from the settings, so both agree."""
    threshold = format_inr(get_settings().approval_threshold_inr)
    preferred = {supplier.id: supplier.name for supplier in SUPPLIERS}
    return {
        "approval-thresholds.md": f"""# Approval thresholds

## When senior approval is required

Every purchase order with a total of {threshold} or more, including GST, requires approval by an
authorised approver before it is issued. Orders below this threshold may proceed without approval
when no other rule applies.

## Orders above their budget

Orders above their approved budget always require approval, whatever their size. This applies even
when the total is far below {threshold}. The approver must see the budget, the order total and the
difference between them.

## Separation of duties

Nobody may approve a purchase they requested themselves. This applies to every role, including
administrators. The request must be decided by a different approver.

## Splitting orders

Splitting one requirement into several smaller orders to stay below the approval threshold is not
allowed. Related orders for the same requirement are added together.
""",
        "preferred-suppliers.md": f"""# Preferred suppliers

## Current preferred suppliers

{preferred[1]} is the preferred supplier for laptops and monitors. {preferred[5]} is the preferred
supplier for office chairs and desks. Both have a long record of on-time delivery and low defects.

## How preference is applied

When two quotations are close in price, choose the preferred supplier. Preference never overrides
the budget: a quotation within budget comes before a preferred supplier that is over budget.

## Reviewing the list

The list of preferred suppliers is reviewed every six months using delivery and quality figures.
A supplier whose on-time rate falls below 80 percent is removed from the list.
""",
        "payment-terms.md": """# Payment terms

## Standard terms

The standard payment term is 30 days from receipt of a correct invoice. Terms of 45 or 60 days are
welcome when the supplier offers them.

## Advance payment

Advance payment above 20 percent of the order value needs written approval from finance. Full
payment before delivery is not accepted.

## Early payment discounts

A discount for early payment may be used when it is at least one percent for payment within ten
days.

## GST on invoices

Invoices must show GST separately, either as IGST or as CGST and SGST, together with the GSTIN of
the supplier.
""",
        "single-source-justification.md": """# Single-source justification

## When it is needed

A purchase supported by only one quotation needs a written single-source justification. Three
comparable quotations are the normal expectation for any order of significant value.

## Accepted reasons

Accepted reasons are compatibility with existing equipment, a sole authorised distributor, or an
emergency that threatens operations. Convenience and habit are not accepted reasons.

## Record keeping

The justification is stored with the purchase request and is reviewed during internal audits.
""",
        "delivery-slas.md": """# Delivery service levels

## Expected delivery times

Standard office and computer equipment should arrive within 21 calendar days of the order. A
quotation that cannot meet the needed-by date must be flagged to the requester.

## Late deliveries

A supplier that delivers more than seven days late without notice receives a formal warning. Two
warnings in one year lead to a performance review.

## Partial deliveries

Partial deliveries are accepted only when they are agreed in writing before shipment.

## Checking delivery estimates

Buyers compare the quoted delivery time with the supplier's current delivery estimate and with its
delivery history. When no estimate is available, the gap must be shown to the approver.
""",
        "vendor-code-of-conduct.md": """# Vendor code of conduct

## Ethics

Suppliers must not offer gifts, commissions or favours to employees involved in a purchase. Any
offer must be reported to the compliance team.

## Labour and safety

Suppliers must follow labour law, pay legal wages and provide safe working conditions. Child
labour and forced labour lead to immediate termination of the relationship.

## Data protection

Suppliers that handle company data must protect it and report any breach within 24 hours.

## Accurate quotations

Quotations must be accurate. Line totals, subtotals and taxes that do not add up are treated as a
warning sign and must be clarified with the supplier before an order is placed.
""",
    }
