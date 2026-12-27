"""The committed sample quotations."""

import io
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import asyncpg
from conftest import superuser_dsn
from reportlab.pdfgen.canvas import Canvas

from procurement.mcp_servers.documents.extraction import FIXTURES

SAMPLES = Path(__file__).resolve().parents[2] / "samples" / "quotations"
MANIFEST: list[dict[str, Any]] = json.loads((SAMPLES / "manifest.json").read_text())
LAPTOPS = [entry for entry in MANIFEST if entry["set"] == "laptops"]
CHAIRS = [entry for entry in MANIFEST if entry["set"] == "office-chairs"]


def sample(entry: dict[str, Any]) -> bytes:
    return (SAMPLES / entry["filename"]).read_bytes()


def unknown_pdf(text: str = "A quotation nobody has seen") -> bytes:
    buffer = io.BytesIO()
    canvas = Canvas(buffer)
    canvas.drawString(72, 720, text)
    canvas.save()
    return buffer.getvalue()


@asynccontextmanager
async def changed_extraction(
    database: str, entry: dict[str, Any], **changes: Any
) -> AsyncIterator[None]:
    """Serve one sample from the extraction cache with changed content."""
    fixture = json.loads((FIXTURES / f"{entry['sha256']}.json").read_text(encoding="utf-8"))
    connection = await asyncpg.connect(superuser_dsn(database))
    try:
        await connection.execute(
            "INSERT INTO erp.quotation_extracts "
            "(file_hash, extractor, extracted, input_tokens, output_tokens) "
            "VALUES ($1, 'fake', $2, 0, 0) "
            "ON CONFLICT (file_hash, extractor) DO UPDATE SET extracted = excluded.extracted",
            entry["sha256"],
            json.dumps({**fixture, **changes}),
        )
        yield
    finally:
        await connection.execute("DELETE FROM erp.quotation_extracts")
        await connection.close()
