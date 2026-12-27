"""The committed sample quotations."""

import io
import json
from pathlib import Path
from typing import Any

from reportlab.pdfgen.canvas import Canvas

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
