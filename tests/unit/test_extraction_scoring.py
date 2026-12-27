import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from extraction_accuracy import as_markdown, measure

from procurement.evals.extraction import field_accuracy, overall_accuracy, score_document
from procurement.mcp_servers.documents.extraction import FixtureExtractor
from procurement.schemas.domain import ExtractedQuotation, LineItem

ROOT = Path(__file__).resolve().parents[2]


def item(sku: str = "A", **changes: Any) -> LineItem:
    values = {"description": "x", "qty": 2, "unit_price": 10.0, "line_total": 20.0, **changes}
    return LineItem(sku=sku, **values)


def quotation(**changes: Any) -> ExtractedQuotation:
    values: dict[str, Any] = {
        "supplier_name_extracted": "Acme Tech Pvt. Ltd.",
        "items": [item()],
        "subtotal": 20.0,
        "tax": 3.6,
        "total": 23.6,
        "delivery_days": 10,
        "payment_terms": "30 days net",
        "validity": date(2027, 1, 31),
        **changes,
    }
    return ExtractedQuotation(**values)


def wrong(**changes: Any) -> list[str]:
    verdicts = score_document(quotation(**changes), quotation())
    return [name for name, correct in verdicts.items() if not correct]


def test_identical_documents_are_all_right() -> None:
    assert wrong() == []


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"total": 23.61}, []),
        ({"total": 23.62}, ["total"]),
        ({"supplier_name_extracted": "ACME  Tech Pvt Ltd", "payment_terms": "30 Days, net"}, []),
        ({"supplier_name_extracted": "Other Ltd"}, ["supplier_name_extracted"]),
        ({"currency": "USD"}, ["currency"]),
        ({"delivery_days": None}, ["delivery_days"]),
        ({"validity": None}, ["validity"]),
        ({"items": [item(qty=3)]}, ["items.A.qty"]),
    ],
)
def test_differences(changes: dict[str, Any], expected: list[str]) -> None:
    assert wrong(**changes) == expected


def test_missing_and_invented_lines_count_as_wrong() -> None:
    fields = ("line_total", "qty", "sku", "unit_price")
    assert wrong(items=[item("B")]) == [f"items.{sku}.{field}" for sku in "AB" for field in fields]


def test_accuracy_is_counted_per_field() -> None:
    documents = [
        {"total": True, "items.A.qty": True, "items.B.qty": False},
        {"total": False, "items.A.qty": True, "items.B.qty": True},
    ]
    assert field_accuracy(documents) == {"items.qty": 0.75, "total": 0.5}
    assert overall_accuracy(documents) == pytest.approx(4 / 6)


async def test_report_covers_every_sample() -> None:
    """With the committed transcriptions in place of a model, every field is right."""
    report = await measure(FixtureExtractor())
    assert report["overall_field_accuracy"] == 1.0
    assert len(report["documents"]) == 8
    flagged = [d["filename"] for d in report["documents"] if d["validation_warnings"]]
    assert len(flagged) == 1
    assert f"| {flagged[0]} | none | subtotal_mismatch:" in as_markdown(report)


def test_no_report_without_a_live_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    command = [sys.executable, "scripts/extraction_accuracy.py"]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    assert result.returncode != 0
    assert "extraction report requires live mode" in result.stderr
