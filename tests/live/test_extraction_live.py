"""Opt-in: read one sample quotation with the real model."""

import json
from pathlib import Path

import pytest

from procurement.config import get_settings
from procurement.mcp_servers.documents.extraction import FIXTURES, ClaudeExtractor
from procurement.schemas.domain import ExtractedQuotation

SAMPLES = Path(__file__).resolve().parents[2] / "samples" / "quotations"


@pytest.mark.live
async def test_live_extraction_reads_the_printed_values() -> None:
    entry = json.loads((SAMPLES / "manifest.json").read_text())[0]
    pdf = (SAMPLES / entry["filename"]).read_bytes()
    result = await ClaudeExtractor(get_settings()).extract(pdf, entry["sha256"])
    expected = ExtractedQuotation.model_validate_json(
        (FIXTURES / f"{entry['sha256']}.json").read_text(encoding="utf-8")
    )
    assert (result.quotation.total, result.quotation.tax) == (expected.total, expected.tax)
    assert [item.sku for item in result.quotation.items] == [item.sku for item in expected.items]
    assert result.input_tokens > 0
