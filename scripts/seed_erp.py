"""Deterministic, idempotent seed of the simulated ERP. All suppliers and prices are fictional.

Supplier and product ids are shared with the supplier portal's data.json and the sample PDFs.
"""

import asyncio
import random
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import asyncpg

from procurement.config import get_settings

SEED = 42
# Fixed anchor: the history never depends on the day the seed runs.
HISTORY_END = date(2026, 12, 1)
HISTORY_DAYS = 730
ORDERS_PER_SUPPLIER = 18

LAPTOP_SKU = "LAP-BIZ-14"
CHAIR_SKU = "CHR-ERG-01"


@dataclass(frozen=True)
class Supplier:
    id: int
    name: str
    country: str
    categories: tuple[str, ...]
    on_time: float
    defects: float
    delay_days: float
    active: bool = True


SUPPLIERS = (
    Supplier(1, "Zentavo Compute Pvt. Ltd.", "IN", ("laptops", "monitors"), 0.97, 0.004, 0.4),
    Supplier(2, "Bytekaveri Systems Pvt. Ltd.", "IN", ("laptops", "networking"), 0.90, 0.012, 1.6),
    Supplier(3, "Laptara Distribution LLP", "IN", ("laptops", "peripherals"), 0.86, 0.018, 2.4),
    Supplier(4, "Qwikdeal Infotech Pvt. Ltd.", "IN", ("laptops", "monitors"), 0.61, 0.061, 9.5),
    Supplier(5, "Aasanika Seating Pvt. Ltd.", "IN", ("office-chairs", "desks"), 0.96, 0.005, 0.6),
    Supplier(6, "Ergovana Furniture LLP", "IN", ("office-chairs", "desks"), 0.89, 0.014, 1.9),
    Supplier(7, "Karyasthal Interiors Pvt. Ltd.", "IN", ("office-chairs",), 0.84, 0.021, 2.8),
    Supplier(8, "Kursighar Traders Ltd.", "IN", ("office-chairs", "desks"), 0.58, 0.072, 11.0),
    Supplier(9, "Netravox Networks Pvt. Ltd.", "IN", ("networking",), 0.91, 0.010, 1.4),
    Supplier(10, "Chhapai Print Solutions LLP", "IN", ("printers",), 0.87, 0.017, 2.2),
    Supplier(11, "Kagazvan Stationers Pvt. Ltd.", "IN", ("stationery",), 0.93, 0.008, 1.0),
    Supplier(12, "Drishyam Displays Ltd.", "IN", ("monitors",), 0.88, 0.015, 2.0),
    Supplier(13, "Tarangini Peripherals Pvt. Ltd.", "IN", ("peripherals",), 0.92, 0.009, 1.2),
    Supplier(
        14, "Straitsmere Components Pte. Ltd.", "SG", ("peripherals", "networking"), 0.85, 0.02, 3.0
    ),
    Supplier(15, "Purvika Supplies LLP", "IN", ("stationery",), 0.75, 0.03, 4.5, active=False),
)

# category -> (sku, name, unit of measure, typical unit price in INR)
PRODUCTS: dict[str, tuple[tuple[str, str, str, int], ...]] = {
    "laptops": (
        (LAPTOP_SKU, "Business laptop 14 inch, 16 GB RAM, 512 GB SSD", "unit", 82_000),
        ("LAP-BIZ-15", "Business laptop 15 inch, 16 GB RAM, 512 GB SSD", "unit", 86_000),
        ("LAP-ULT-13", "Ultralight laptop 13 inch, 16 GB RAM, 1 TB SSD", "unit", 1_15_000),
        ("LAP-DEV-16", "Developer laptop 16 inch, 32 GB RAM, 1 TB SSD", "unit", 1_20_000),
        ("LAP-STD-14", "Standard laptop 14 inch, 8 GB RAM, 256 GB SSD", "unit", 60_000),
    ),
    "office-chairs": (
        (CHAIR_SKU, "Ergonomic office chair, mesh back, adjustable arms", "unit", 11_500),
        ("CHR-ERG-02", "Ergonomic office chair with headrest", "unit", 14_500),
        ("CHR-VIS-01", "Visitor chair, stackable", "unit", 3_800),
        ("CHR-EXE-01", "Executive chair, high back", "unit", 19_500),
        ("CHR-STO-01", "Drafting stool, height adjustable", "unit", 7_200),
    ),
    "desks": (
        ("DSK-STD-12", "Office desk 120 cm", "unit", 9_800),
        ("DSK-STD-15", "Office desk 150 cm", "unit", 12_400),
        ("DSK-HGT-14", "Height-adjustable desk 140 cm", "unit", 32_000),
        ("DSK-MTG-24", "Meeting table 240 cm", "unit", 41_000),
        ("DSK-PED-03", "Mobile pedestal, three drawers", "unit", 6_500),
    ),
    "monitors": (
        ("MON-24-FHD", "Monitor 24 inch Full HD", "unit", 11_000),
        ("MON-27-QHD", "Monitor 27 inch QHD", "unit", 21_500),
        ("MON-27-4K", "Monitor 27 inch 4K", "unit", 31_000),
        ("MON-34-UW", "Ultrawide monitor 34 inch", "unit", 46_000),
        ("MON-ARM-01", "Monitor arm, single", "unit", 4_200),
    ),
    "networking": (
        ("NET-SW-24", "Managed switch, 24 ports", "unit", 38_000),
        ("NET-SW-48", "Managed switch, 48 ports", "unit", 72_000),
        ("NET-AP-06", "Wireless access point, Wi-Fi 6", "unit", 16_500),
        ("NET-RT-01", "Branch router", "unit", 54_000),
        ("NET-CB-06", "Cat 6 cable, 305 m box", "box", 8_400),
    ),
    "printers": (
        ("PRN-LAS-MO", "Mono laser printer", "unit", 18_500),
        ("PRN-LAS-CO", "Colour laser printer", "unit", 42_000),
        ("PRN-MFP-A3", "Multifunction printer A3", "unit", 1_45_000),
        ("PRN-LBL-01", "Label printer", "unit", 12_800),
        ("PRN-TON-BK", "Black toner cartridge", "unit", 5_600),
    ),
    "peripherals": (
        ("PER-KBM-01", "Wireless keyboard and mouse set", "set", 2_400),
        ("PER-DCK-01", "USB-C docking station", "unit", 12_500),
        ("PER-HDS-01", "Noise-cancelling headset", "unit", 8_900),
        ("PER-CAM-01", "Conference webcam", "unit", 6_800),
        ("PER-BAG-14", "Laptop backpack 14 inch", "unit", 1_900),
    ),
    "stationery": (
        ("STA-PAP-A4", "A4 copier paper, box of 5 reams", "box", 1_450),
        ("STA-NBK-A5", "A5 notebook, pack of 10", "pack", 650),
        ("STA-PEN-BL", "Blue ballpoint pens, box of 50", "box", 480),
        ("STA-WBM-04", "Whiteboard markers, set of 4", "set", 180),
        ("STA-FLD-A4", "A4 file folders, pack of 25", "pack", 720),
    ),
}

# Stock held on purpose below the reorder point, across both warehouses.
LOW_STOCK = {LAPTOP_SKU, CHAIR_SKU, "NET-AP-06", "PRN-TON-BK"}
WAREHOUSES = ("Pune", "Bengaluru")

Rows = list[tuple[Any, ...]]


def build_rows() -> dict[str, Rows]:
    """Return every seed row per table. Pure: the same rows on every call."""
    rng = random.Random(SEED)
    rows: dict[str, Rows] = {
        "suppliers": [(s.id, s.name, s.country, list(s.categories), s.active) for s in SUPPLIERS],
        "products": [
            (sku, name, category, uom)
            for category, items in PRODUCTS.items()
            for sku, name, uom, _ in items
        ],
    }
    rows["supplier_performance"] = [
        (
            supplier.id,
            f"{year}-Q{quarter}",
            round(min(1.0, max(0.0, supplier.on_time + rng.uniform(-0.02, 0.02))), 3),
            round(max(0.0, supplier.defects * rng.uniform(0.8, 1.2)), 4),
            round(max(0.0, supplier.delay_days * rng.uniform(0.8, 1.2)), 1),
            rng.randint(6, 30),
        )
        for supplier in SUPPLIERS
        for year in (2025, 2026)
        for quarter in (1, 2, 3, 4)
    ]
    rows["inventory"] = []
    for items in PRODUCTS.values():
        for sku, *_ in items:
            for warehouse in WAREHOUSES:
                reorder_point = rng.randint(10, 40)
                on_hand = (
                    rng.randint(0, 4) if sku in LOW_STOCK else reorder_point + rng.randint(5, 80)
                )
                rows["inventory"].append(
                    (sku, warehouse, on_hand, reorder_point, rng.randint(5, 21))
                )
    rows["purchase_orders"] = _orders(rng)
    rows["quotation_records"] = [
        (index, order[3], order[4], round(order[6] * rng.uniform(1.0, 1.06), 2), order[7])
        for index, order in enumerate(rows["purchase_orders"], start=1)
    ]
    return rows


def _orders(rng: random.Random) -> Rows:
    orders: Rows = []
    for supplier in SUPPLIERS:
        catalog = [item for category in supplier.categories for item in PRODUCTS[category]]
        for _ in range(ORDERS_PER_SUPPLIER):
            sku, _, _, price = rng.choice(catalog)
            ordered = HISTORY_END - timedelta(days=rng.randint(20, HISTORY_DAYS))
            late = rng.random() > supplier.on_time
            delay = rng.randint(1, max(2, round(supplier.delay_days * 2))) if late else 0
            delivered = min(ordered + timedelta(days=rng.randint(5, 14) + delay), HISTORY_END)
            orders.append(
                (
                    f"PO-H{len(orders) + 1:04d}",
                    None,
                    1,
                    supplier.id,
                    sku,
                    float(rng.randint(2, 40)),
                    round(price * rng.uniform(0.94, 1.08), 2),
                    ordered,
                    delivered,
                    "delivered",
                )
            )
    return orders


async def seed(connection: asyncpg.Connection) -> dict[str, int]:
    order = (
        "suppliers",
        "supplier_performance",
        "products",
        "inventory",
        "purchase_orders",
        "quotation_records",
    )
    rows = build_rows()
    counts: dict[str, int] = {}
    async with connection.transaction():
        for table in order:
            marks = ", ".join(f"${i}" for i in range(1, len(rows[table][0]) + 1))
            await connection.executemany(
                f"INSERT INTO erp.{table} VALUES ({marks}) ON CONFLICT DO NOTHING", rows[table]
            )
            counts[table] = await connection.fetchval(f"SELECT count(*) FROM erp.{table}")
    return counts


async def main() -> None:
    connection = await asyncpg.connect(get_settings().dsn("admin"))
    try:
        counts = await seed(connection)
    finally:
        await connection.close()
    print("erp seeded: " + ", ".join(f"{table}={count}" for table, count in counts.items()))


if __name__ == "__main__":
    asyncio.run(main())
