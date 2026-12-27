"""Conversion of database rows to plain JSON values."""

from collections.abc import Iterable
from decimal import Decimal
from typing import Any

import asyncpg
from pydantic_core import to_jsonable_python


def to_json_rows(records: Iterable[asyncpg.Record]) -> list[dict[str, Any]]:
    return [
        {
            key: float(value) if isinstance(value, Decimal) else to_jsonable_python(value)
            for key, value in record.items()
        }
        for record in records
    ]
