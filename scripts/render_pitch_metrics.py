"""Write the measured cost and accuracy into the pitch overview. Never writes a figure that was not
measured: without measurements the page says so."""

import argparse
import json
from pathlib import Path
from typing import Any

from check_docs import METRICS_END, METRICS_START

from procurement.config import Settings, get_settings
from procurement.money import format_inr

ROOT = Path(__file__).resolve().parents[1]
NOT_MEASURED = (
    "Not yet measured: run `make demo-live` and `make extraction-report` (paid API key required)"
)


def _load(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    content: dict[str, Any] = json.loads(path.read_text())
    return content


def _money(usd: float | None, settings: Settings) -> str:
    if usd is None:
        return "unknown, because no model price was configured"
    rupees = f" ({format_inr(usd * settings.usd_inr_rate)})" if settings.usd_inr_rate else ""
    return f"USD {usd:.4f}{rupees}"


def _cost_per_pdf(report: dict[str, Any], settings: Settings) -> float | None:
    price = settings.model_prices_usd_per_mtok.get(report["model"])
    if price is None:
        return None
    total = (
        report["total_input_tokens"] * price.input + report["total_output_tokens"] * price.output
    )
    return total / 1e6 / len(report["documents"])


def render(pitch: dict[str, Any] | None, report: dict[str, Any] | None, settings: Settings) -> str:
    """The content between the markers."""
    if pitch is None and report is None:
        return NOT_MEASURED
    lines = []
    if pitch is None:
        lines.append("- Cost per request: not yet measured, run `make demo-live`")
    else:
        lines += [
            f"- Model cost of a first request: {_money(pitch['cost_per_first_request'], settings)}",
            f"- Model cost of a repeat request: "
            f"{_money(pitch['cost_per_repeat_request'], settings)}",
            "",
            "A repeat request is cheaper because its quotations have been read before and come "
            "from the cache, while a first request pays for reading every PDF.",
            "",
        ]
    if report is None:
        lines.append("- Extraction accuracy: not yet measured, run `make extraction-report`")
    else:
        lines += [
            f"- Fields read correctly from the sample PDFs: {report['overall_field_accuracy']:.1%}",
            f"- Cost of reading one PDF: {_money(_cost_per_pdf(report, settings), settings)}",
        ]
    return "\n".join(lines)


def update_page(page: Path, content: str) -> None:
    before, _, rest = page.read_text().partition(METRICS_START)
    _, _, after = rest.partition(METRICS_END)
    page.write_text(f"{before}{METRICS_START}\n{content}\n{METRICS_END}{after}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Render measured figures into the pitch overview.")
    parser.add_argument("--metrics", type=Path, default=ROOT / "evals")
    parser.add_argument("--page", type=Path, default=ROOT / "docs" / "pitch-overview.md")
    arguments = parser.parse_args()
    content = render(
        _load(arguments.metrics / "pitch_metrics.json"),
        _load(arguments.metrics / "extraction_report.json"),
        get_settings(),
    )
    update_page(arguments.page, content)
    print(content)


if __name__ == "__main__":
    main()
