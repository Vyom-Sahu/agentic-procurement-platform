import typing

import pytest
from pydantic import BaseModel, ValidationError

from procurement.schemas import domain
from procurement.schemas.domain import (
    ApprovalDecision,
    DataGap,
    ExtractedQuotation,
    Quotation,
    Recommendation,
)

ITEM = {"sku": "S", "description": "d", "qty": 1, "unit_price": 10, "line_total": 10}
MONEY_FIELDS = {"unit_price", "line_total", "subtotal", "tax", "total"}


def extracted(**changes: object) -> ExtractedQuotation:
    data = {"supplier_name_extracted": "A", "items": [ITEM], "subtotal": 10, "total": 10, **changes}
    return ExtractedQuotation.model_validate(data)


def test_rejection_requires_a_comment() -> None:
    for comment in (None, "", "   "):
        with pytest.raises(ValidationError):
            ApprovalDecision(decision="reject", comment=comment)
    assert ApprovalDecision(decision="reject", comment="too expensive").comment
    assert ApprovalDecision(decision="approve").comment is None
    with pytest.raises(ValidationError):
        ApprovalDecision.model_validate({"decision": "request_changes", "comment": "x"})


def test_extracted_quotation_limits() -> None:
    assert extracted().currency == "INR"
    with pytest.raises(ValidationError):
        extracted(items=[{**ITEM, "description": "x" * 301}])
    with pytest.raises(ValidationError):
        extracted(items=[])


def test_upload_facts_are_not_part_of_the_extraction() -> None:
    upload_fields = {"supplier_id", "document_id", "file_hash", "validation_warnings"}
    assert not upload_fields & set(ExtractedQuotation.model_fields)
    assert set(Quotation.model_fields) - set(ExtractedQuotation.model_fields) == upload_fields


def test_recommendation_separates_gaps_from_warnings() -> None:
    fields = Recommendation.model_fields
    assert fields["data_gaps"].annotation == list[DataGap]
    assert fields["warnings"].annotation == list[str]


def test_every_money_field_is_a_float() -> None:
    checked = 0
    for model in vars(domain).values():
        if not (isinstance(model, type) and issubclass(model, BaseModel)):
            continue
        for name, field in model.model_fields.items():
            if name in MONEY_FIELDS or name.endswith("_inr"):
                assert float in (field.annotation, *typing.get_args(field.annotation)), name
                checked += 1
    assert checked > 20
