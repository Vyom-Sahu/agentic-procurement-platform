"""Measure how well the live model reads the sample quotations. Needs an API key and costs money.

The extractor is called directly, so results cached by earlier runs are never counted.
"""

import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from generate_sample_docs import QUOTES, SUPPLIER_NAMES, Quote

from procurement.config import Settings, get_settings
from procurement.evals.extraction import field_accuracy, overall_accuracy, score_document
from procurement.mcp_servers.documents.extraction import ClaudeExtractor, Extractor
from procurement.mcp_servers.documents.validation import validation_warnings

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples" / "quotations"
REPORTS = ROOT / "evals"


async def measure(extractor: Extractor) -> dict[str, Any]:
    """Read every sample once and score it against what is printed on it."""
    manifest = json.loads((SAMPLES / "manifest.json").read_text())
    hashes = {entry["filename"]: entry["sha256"] for entry in manifest}
    documents = [await _measure_one(extractor, quote, hashes[quote.filename]) for quote in QUOTES]
    verdicts = [document["fields"] for document in documents]
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": extractor.name,
        "overall_field_accuracy": overall_accuracy(verdicts),
        "field_accuracy": field_accuracy(verdicts),
        "total_input_tokens": sum(document["input_tokens"] for document in documents),
        "total_output_tokens": sum(document["output_tokens"] for document in documents),
        "total_seconds": round(sum(document["seconds"] for document in documents), 2),
        "documents": documents,
    }


async def _measure_one(extractor: Extractor, quote: Quote, file_hash: str) -> dict[str, Any]:
    pdf = (SAMPLES / quote.filename).read_bytes()
    start = time.perf_counter()
    extraction = await extractor.extract(pdf, file_hash)
    return {
        "filename": quote.filename,
        "layout": quote.layout,
        "fields": score_document(extraction.quotation, quote.truth()),
        "validation_warnings": validation_warnings(
            extraction.quotation, SUPPLIER_NAMES[quote.supplier_id]
        ),
        "input_tokens": extraction.input_tokens,
        "output_tokens": extraction.output_tokens,
        "seconds": round(time.perf_counter() - start, 2),
    }


def as_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Extraction accuracy",
        "",
        f"Model {report['model']}, measured {report['generated_at']}. "
        f"Overall field accuracy {report['overall_field_accuracy']:.1%}, "
        f"{report['total_input_tokens']} input and {report['total_output_tokens']} output tokens, "
        f"{report['total_seconds']} s.",
        "",
        "| Field | Accuracy |",
        "| --- | --- |",
        *(f"| {name} | {share:.1%} |" for name, share in report["field_accuracy"].items()),
        "",
        "| Document | Wrong fields | Validation warnings | Tokens in / out | Seconds |",
        "| --- | --- | --- | --- | --- |",
    ]
    for document in report["documents"]:
        wrong = [name for name, correct in document["fields"].items() if not correct]
        lines.append(
            f"| {document['filename']} | {', '.join(wrong) or 'none'} "
            f"| {', '.join(document['validation_warnings']) or 'none'} "
            f"| {document['input_tokens']} / {document['output_tokens']} "
            f"| {document['seconds']} |"
        )
    return "\n".join(lines) + "\n"


def run_report(settings: Settings) -> dict[str, Any]:
    """Measure the live model and write both report files."""
    if settings.llm_provider != "anthropic" or settings.anthropic_api_key is None:
        raise SystemExit(
            "extraction report requires live mode: set LLM_PROVIDER=anthropic and ANTHROPIC_API_KEY"
        )
    report = asyncio.run(measure(ClaudeExtractor(settings)))
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / "extraction_report.json").write_text(json.dumps(report, indent=2) + "\n")
    (REPORTS / "extraction_report.md").write_text(as_markdown(report))
    return report


if __name__ == "__main__":
    print(as_markdown(run_report(get_settings())))
