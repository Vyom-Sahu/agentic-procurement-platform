"""Opt-in: the live model must read the sample quotations almost perfectly."""

import pytest
from extraction_accuracy import as_markdown, run_report

from procurement.config import get_settings

TARGET = 0.95


@pytest.mark.live
def test_extraction_accuracy_reaches_the_target() -> None:
    report = run_report(get_settings())
    table = as_markdown(report)
    two_tax_lines = [document for document in report["documents"] if document["layout"] == 2]
    assert two_tax_lines
    # CGST and SGST are printed separately and must be added up.
    assert all(document["fields"]["tax"] for document in two_tax_lines), table
    assert report["overall_field_accuracy"] >= TARGET, table
