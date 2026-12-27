import re

import seed_erp

LEGAL_SUFFIXES = {"pvt", "ltd", "llp", "pte", "limited", "private"}


def test_rows_are_deterministic() -> None:
    assert seed_erp.build_rows() == seed_erp.build_rows()


def test_supplier_names_stay_distinct_without_legal_suffixes() -> None:
    names = {
        " ".join(w for w in re.findall(r"\w+", s.name.casefold()) if w not in LEGAL_SUFFIXES)
        for s in seed_erp.SUPPLIERS
    }
    assert len(names) == len(seed_erp.SUPPLIERS) >= 12


def test_demo_products_are_short_on_stock() -> None:
    inventory = seed_erp.build_rows()["inventory"]
    for sku in (seed_erp.LAPTOP_SKU, seed_erp.CHAIR_SKU):
        rows = [row for row in inventory if row[0] == sku]
        assert rows
        assert all(on_hand < reorder for _, _, on_hand, reorder, _ in rows)


def test_history_spans_two_years_and_orders_only_what_a_supplier_sells() -> None:
    orders = seed_erp.build_rows()["purchase_orders"]
    assert len(orders) >= 200
    dates = [order[7] for order in orders]
    assert (max(dates) - min(dates)).days > 600
    sold = {
        s.id: {i[0] for c in s.categories for i in seed_erp.PRODUCTS[c]} for s in seed_erp.SUPPLIERS
    }
    assert all(order[4] in sold[order[3]] for order in orders)
    assert all(order[8] >= order[7] for order in orders)
