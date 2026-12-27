import hashlib
import json
import shutil
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest
from pypdf import PdfReader
from seed_erp import SUPPLIERS

from procurement.money import format_inr
from procurement.schemas.domain import ExtractedQuotation

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "samples/quotations"
FIXTURES = ROOT / "src/procurement/fixtures/extraction"
MANIFEST: list[dict[str, Any]] = json.loads((SAMPLES / "manifest.json").read_text())


def truth(entry: dict[str, Any]) -> ExtractedQuotation:
    return ExtractedQuotation.model_validate_json(
        (FIXTURES / f"{entry['sha256']}.json").read_text()
    )


def pdf_text(entry: dict[str, Any]) -> str:
    pages = PdfReader(SAMPLES / entry["filename"]).pages
    return "\n".join(page.extract_text() for page in pages)


def test_manifest_covers_two_sets_of_four_suppliers() -> None:
    suppliers = defaultdict(set)
    for entry in MANIFEST:
        suppliers[entry["set"]].add(entry["supplier_id"])
    assert {name: len(ids) for name, ids in suppliers.items()} == {"laptops": 4, "office-chairs": 4}
    assert {path.stem for path in FIXTURES.glob("*.json")} == {e["sha256"] for e in MANIFEST}


@pytest.mark.parametrize("entry", MANIFEST, ids=lambda entry: entry["filename"])
def test_pdf_matches_its_ground_truth(entry: dict[str, Any]) -> None:
    data = (SAMPLES / entry["filename"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == entry["sha256"]
    fixture, text = truth(entry), pdf_text(entry)
    assert fixture.currency == "INR"
    assert fixture.supplier_name_extracted in text
    assert fixture.supplier_name_extracted == SUPPLIERS[entry["supplier_id"] - 1].name
    for amount in (fixture.total, fixture.subtotal, *(i.line_total for i in fixture.items)):
        assert format_inr(amount) in text
    line = next(item for item in fixture.items if item.sku == entry["requested_sku"])
    assert line.qty == entry["requested_qty"]
    assert fixture.subtotal + fixture.tax == pytest.approx(fixture.total)
    items_add_up = sum(item.line_total for item in fixture.items) == fixture.subtotal
    assert items_add_up is not entry["has_arithmetic_error"]


def test_totals_sit_on_the_intended_side_of_the_threshold() -> None:
    for entry in MANIFEST:
        total = truth(entry).total
        low, high = (7e5, 13e5) if entry["set"] == "laptops" else (2e5, 4e5)
        assert low <= total <= high
        assert (total >= 500_000) is (entry["set"] == "laptops")


def test_exactly_one_laptop_quote_has_the_arithmetic_error() -> None:
    assert [e["set"] for e in MANIFEST if e["has_arithmetic_error"]] == ["laptops"]


def test_each_set_requests_one_sku_and_quantity() -> None:
    for name in ("laptops", "office-chairs"):
        wanted = {(e["requested_sku"], e["requested_qty"]) for e in MANIFEST if e["set"] == name}
        assert len(wanted) == 1


def test_split_gst_is_summed_in_the_fixture() -> None:
    split = [entry for entry in MANIFEST if "CGST" in pdf_text(entry)]
    assert len(split) == 4
    for entry in split:
        text, fixture = pdf_text(entry), truth(entry)
        half = round(fixture.subtotal * 0.09, 2)
        assert "SGST" in text
        assert text.count(format_inr(half)) == 2
        assert fixture.tax == pytest.approx(half * 2)


def test_check_names_a_modified_pdf(tmp_path: Path) -> None:
    for folder in ("scripts", "samples", "src/procurement/fixtures"):
        shutil.copytree(ROOT / folder, tmp_path / folder)
    command = [sys.executable, "scripts/generate_sample_docs.py", "--check"]
    clean = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=False)
    assert clean.returncode == 0, clean.stderr
    assert len(list((tmp_path / "data/policies").glob("*.md"))) == 6
    assert len(list((tmp_path / "data/history").glob("*.md"))) == 10
    target = tmp_path / "samples/quotations" / MANIFEST[0]["filename"]
    data = bytearray(target.read_bytes())
    data[-10] ^= 1
    target.write_bytes(data)
    broken = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=False)
    assert broken.returncode != 0
    assert MANIFEST[0]["filename"] in broken.stderr
