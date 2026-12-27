"""Sample quotation PDFs with their ground truth, plus the policy and history corpus.

--check (default) regenerates the PDFs, fixtures and manifest and fails if any byte differs from the
committed files. --write replaces the committed files after an intentional change. Both write the
policy and history corpus under data/. All suppliers are fictional.
"""

import argparse
import hashlib
import io
import json
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from policy_corpus import policies
from reportlab import rl_config
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Flowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from seed_erp import CHAIR_SKU, LAPTOP_SKU, PRODUCTS, SUPPLIERS, build_rows

from procurement.money import format_inr
from procurement.schemas.domain import ExtractedQuotation, LineItem

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = Path("samples/quotations")
FIXTURES = Path("src/procurement/fixtures/extraction")
VALID_UNTIL = date(2027, 12, 31)
FOOTER = "Sample document for a software demonstration. The supplier is fictional."

SUPPLIER_NAMES = {supplier.id: supplier.name for supplier in SUPPLIERS}
PRODUCT_NAMES = {sku: name for items in PRODUCTS.values() for sku, name, *_ in items}


@dataclass(frozen=True)
class Quote:
    set: str
    supplier_id: int
    layout: int
    lines: tuple[tuple[str, int, float], ...]
    delivery_days: int
    payment_terms: str
    subtotal_error: float = 0

    @property
    def filename(self) -> str:
        slug = "-".join(SUPPLIER_NAMES[self.supplier_id].lower().split()[:2])
        return f"{self.set}-{slug}.pdf"

    @property
    def subtotal(self) -> float:
        return sum(qty * price for _, qty, price in self.lines) + self.subtotal_error

    @property
    def tax_lines(self) -> list[tuple[str, float]]:
        if self.layout == 1:
            return [("IGST @ 18%", round(self.subtotal * 0.18, 2))]
        half = round(self.subtotal * 0.09, 2)
        return [("CGST @ 9%", half), ("SGST @ 9%", half)]

    def truth(self) -> ExtractedQuotation:
        """Exactly what is printed on the document, including the deliberate mistake."""
        tax = round(sum(amount for _, amount in self.tax_lines), 2)
        return ExtractedQuotation(
            supplier_name_extracted=SUPPLIER_NAMES[self.supplier_id],
            currency="INR",
            items=[
                LineItem(
                    sku=sku,
                    description=PRODUCT_NAMES[sku],
                    qty=qty,
                    unit_price=price,
                    line_total=qty * price,
                )
                for sku, qty, price in self.lines
            ],
            subtotal=self.subtotal,
            tax=tax,
            total=round(self.subtotal + tax, 2),
            delivery_days=self.delivery_days,
            payment_terms=self.payment_terms,
            validity=VALID_UNTIL,
        )


def laptops(supplier_id: int, layout: int, price: float, bag: float, **rest: Any) -> Quote:
    lines = ((LAPTOP_SKU, 10, price), ("PER-BAG-14", 10, bag))
    return Quote("laptops", supplier_id, layout, lines, **rest)


def chairs(supplier_id: int, layout: int, price: float, visitor: float, **rest: Any) -> Quote:
    lines = ((CHAIR_SKU, 20, price), ("CHR-VIS-01", 4, visitor))
    return Quote("office-chairs", supplier_id, layout, lines, **rest)


REQUESTED = {"laptops": (LAPTOP_SKU, 10), "office-chairs": (CHAIR_SKU, 20)}
QUOTES = (
    laptops(1, 1, 82_000, 1_850, delivery_days=10, payment_terms="30 days net"),
    laptops(2, 2, 81_200, 1_900, delivery_days=14, payment_terms="45 days net"),
    laptops(3, 1, 79_900, 1_750, delivery_days=18, payment_terms="30 days net"),
    laptops(
        4, 2, 74_500, 1_600, delivery_days=30, payment_terms="50% advance", subtotal_error=5_000
    ),
    chairs(5, 1, 11_400, 3_700, delivery_days=9, payment_terms="30 days net"),
    chairs(6, 2, 10_900, 3_600, delivery_days=15, payment_terms="30 days net"),
    chairs(7, 1, 10_700, 3_550, delivery_days=20, payment_terms="45 days net"),
    chairs(8, 2, 9_900, 3_300, delivery_days=28, payment_terms="50% advance"),
)


def render_pdf(quote: Quote) -> bytes:
    """Render one quotation. The bytes are reproducible: fixed metadata and no compression."""
    truth = quote.truth()
    styles = getSampleStyleSheet()
    first = quote.layout == 1
    reference = f"Q-{quote.supplier_id:02d}-{'LAP' if quote.set == 'laptops' else 'CHR'}"
    valid = truth.validity.strftime("%d %B %Y") if truth.validity else ""
    head = (
        ["SKU", "Description", "Qty", "Unit price", "Line total"]
        if first
        else ["Item code", "Particulars", "Quantity", "Rate", "Amount"]
    )
    rows = [head] + [
        [
            item.sku,
            Paragraph(item.description, styles["BodyText"]),
            f"{item.qty:g}",
            format_inr(item.unit_price),
            format_inr(item.line_total),
        ]
        for item in truth.items
    ]
    totals = [
        ("Subtotal" if first else "Taxable value", truth.subtotal),
        *quote.tax_lines,
        ("Grand total" if first else "Total payable", truth.total),
    ]
    rows += [["", "", "", label, format_inr(amount)] for label, amount in totals]
    table = Table(rows, colWidths=[26 * mm, 62 * mm, 18 * mm, 34 * mm, 36 * mm])
    table.setStyle(TableStyle(_table_style(first, len(truth.items))))
    terms = (
        f"Delivery: {truth.delivery_days} days from order. Payment terms: {truth.payment_terms}. "
        f"Valid until {valid}."
        if first
        else f"Dispatch within {truth.delivery_days} days of your purchase order.<br/>"
        f"Terms of payment: {truth.payment_terms}<br/>Offer valid up to {valid}"
    )
    story: list[Flowable] = [
        Paragraph(truth.supplier_name_extracted, styles["Title"]),
        Paragraph("QUOTATION" if first else "PRICE OFFER", styles["Heading2"]),
        Paragraph(f"Reference: {reference}", styles["BodyText"]),
        Spacer(1, 6 * mm),
        table,
        Spacer(1, 6 * mm),
        Paragraph(terms, styles["BodyText"]),
        Spacer(1, 10 * mm),
        Paragraph(FOOTER, styles["Italic"]),
    ]
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer, pagesize=A4, title=f"Quotation {reference}", author=truth.supplier_name_extracted
    )
    document.build(story)
    return buffer.getvalue()


def _table_style(first: bool, item_count: int) -> list[tuple[Any, ...]]:
    style: list[tuple[Any, ...]] = [
        ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTNAME", (3, -1), (-1, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
    ]
    if first:
        style += [
            ("GRID", (0, 0), (-1, item_count), 0.5, colors.grey),
            ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ]
    else:
        style += [
            ("LINEBELOW", (0, 0), (-1, 0), 1, colors.black),
            ("LINEBELOW", (0, item_count), (-1, item_count), 0.5, colors.black),
        ]
    return style


def build_committed_files() -> dict[Path, bytes]:
    """Every generated file that is committed, by path relative to the repository."""
    rl_config.invariant = 1
    rl_config.pageCompression = 0
    files: dict[Path, bytes] = {}
    manifest = []
    for quote in QUOTES:
        pdf = render_pdf(quote)
        sha256 = hashlib.sha256(pdf).hexdigest()
        files[SAMPLES / quote.filename] = pdf
        files[FIXTURES / f"{sha256}.json"] = _json(quote.truth().model_dump(mode="json"))
        sku, qty = REQUESTED[quote.set]
        manifest.append(
            {
                "filename": quote.filename,
                "sha256": sha256,
                "supplier_id": quote.supplier_id,
                "set": quote.set,
                "requested_sku": sku,
                "requested_qty": qty,
                "has_arithmetic_error": quote.subtotal_error != 0,
            }
        )
    files[SAMPLES / "manifest.json"] = _json(manifest)
    return files


def _json(value: Any) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def history_digests() -> dict[str, str]:
    """Return file name -> markdown summary of the seeded history of the first ten suppliers."""
    rows = build_rows()
    orders: dict[int, list[tuple[Any, ...]]] = defaultdict(list)
    for order in rows["purchase_orders"]:
        orders[order[3]].append(order)
    digests: dict[str, str] = {}
    for supplier in SUPPLIERS[:10]:
        periods = [row for row in rows["supplier_performance"] if row[0] == supplier.id]
        latest = periods[-1]
        own = sorted(orders[supplier.id], key=lambda order: order[7])
        spend = sum(order[5] * order[6] for order in own)
        slug = "-".join(supplier.name.lower().split()[:2])
        digests[f"{slug}.md"] = f"""# {supplier.name}: purchase history

## Summary

{supplier.name} supplies {", ".join(supplier.categories)}. The history holds {len(own)} purchase
orders between {own[0][7]:%B %Y} and {own[-1][7]:%B %Y}, worth {format_inr(spend)} in total.

## Delivery performance

In {latest[1]} the on-time delivery rate of {supplier.name} was {latest[2]:.1%}, with an average
delay of {latest[4]} days on late orders. {_verdict(supplier.on_time)}

## Quality

The defect rate of {supplier.name} in {latest[1]} was {latest[3]:.2%} over {latest[5]} orders.
"""
    return digests


def _verdict(on_time: float) -> str:
    if on_time >= 0.95:
        return "Deliveries are consistently punctual."
    if on_time >= 0.8:
        return "Deliveries are usually punctual, with occasional delays."
    return "Late deliveries are frequent and several orders needed escalation."


def write_corpus(root: Path) -> None:
    for folder, texts in (("policies", policies()), ("history", history_digests())):
        target = root / "data" / folder
        target.mkdir(parents=True, exist_ok=True)
        for name, text in texts.items():
            (target / name).write_text(text, encoding="utf-8")


def existing_files(root: Path) -> set[Path]:
    found = [*(root / SAMPLES).glob("*"), *(root / FIXTURES).glob("*.json")]
    return {path.relative_to(root) for path in found}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify the committed files (default)")
    mode.add_argument("--write", action="store_true", help="replace the committed files")
    arguments = parser.parse_args()

    files = build_committed_files()
    if arguments.write:
        for path in existing_files(ROOT) - set(files):
            (ROOT / path).unlink()
        for path, content in files.items():
            (ROOT / path).parent.mkdir(parents=True, exist_ok=True)
            (ROOT / path).write_bytes(content)
    else:
        different = [
            path
            for path in sorted(set(files) | existing_files(ROOT))
            if not (ROOT / path).is_file() or (ROOT / path).read_bytes() != files.get(path)
        ]
        if different:
            print("generated samples differ from the committed files:", file=sys.stderr)
            for path in different:
                print(f"  {path}", file=sys.stderr)
            sys.exit(1)
    write_corpus(ROOT)
    print(f"{len(QUOTES)} sample quotations {'written' if arguments.write else 'verified'}")


if __name__ == "__main__":
    main()
