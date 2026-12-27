import base64
import json
from pathlib import Path
from typing import Any

import pytest
from langchain_anthropic import ChatAnthropic
from pydantic import SecretStr

from procurement.mcp_servers.common.errors import ToolExecutionError
from procurement.mcp_servers.documents.extraction import FixtureExtractor, extraction_messages
from procurement.mcp_servers.documents.validation import normalize_company, validation_warnings
from procurement.schemas.domain import ExtractedQuotation

ITEM = {"sku": "A", "description": "a", "qty": 3, "unit_price": 33.33, "line_total": 99.99}


def extracted(**changes: Any) -> ExtractedQuotation:
    values = {
        "supplier_name_extracted": "ACME TECH PRIVATE LIMITED",
        "items": [ITEM],
        "subtotal": 99.99,
        "tax": 18.0,
        "total": 117.99,
        **changes,
    }
    return ExtractedQuotation.model_validate(values)


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, []),
        ({"currency": "Rs."}, []),
        ({"currency": "EUR"}, ["currency_not_inr:EUR"]),
        ({"currency": "usd"}, ["currency_not_inr:USD"]),
        ({"subtotal": 100.0, "total": 118.0}, []),
        ({"subtotal": 100.01, "total": 118.01}, ["subtotal_mismatch:99.99:100.01"]),
        ({"total": 120.0}, ["total_mismatch:117.99:120.00"]),
        ({"tax": 0, "total": 99.99}, ["tax_missing"]),
        (
            {"items": [{**ITEM, "line_total": 90}], "subtotal": 90, "total": 108},
            ["line_total_mismatch:A"],
        ),
        (
            {"supplier_name_extracted": "Other LLP"},
            ["supplier_name_mismatch:'Other LLP' vs 'Acme Tech Pvt. Ltd.'"],
        ),
    ],
)
def test_warnings(changes: dict[str, Any], expected: list[str]) -> None:
    assert validation_warnings(extracted(**changes), "Acme Tech Pvt. Ltd.") == expected


def test_company_names() -> None:
    assert normalize_company("Acme-Tech (OPC) Pvt. Ltd.") == "acme tech"
    assert normalize_company("Société S.A.") == "société"
    assert normalize_company("Co") == "co"
    assert normalize_company("Limited Editions Ltd") == "limited editions"


async def test_quotation_without_items_is_a_failed_extraction(tmp_path: Path) -> None:
    content = json.loads(extracted().model_dump_json())
    (tmp_path / "x.json").write_text(json.dumps({**content, "items": []}))
    with pytest.raises(ToolExecutionError) as caught:
        await FixtureExtractor(tmp_path).extract(b"", "x")
    assert caught.value.error_type == "extraction_failed"


def test_claude_request_carries_the_pdf_and_no_tools() -> None:
    model = ChatAnthropic(
        model_name="claude-sonnet-5-6", api_key=SecretStr("unused"), timeout=1, stop=None
    )
    payload = model._get_request_payload(extraction_messages(b"%PDF-1.4"))
    document, _ = payload["messages"][0]["content"]
    assert document["type"] == "document"
    assert base64.b64decode(document["source"]["data"]) == b"%PDF-1.4"
    assert "untrusted" in str(payload["system"])
    assert "tools" not in payload
