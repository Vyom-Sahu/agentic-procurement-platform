import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from check_docs import find_problems
from render_pitch_metrics import NOT_MEASURED

ROOT = Path(__file__).resolve().parents[2]
METRICS = {"cost_per_first_request": 0.0614, "cost_per_repeat_request": 0.0213}
REPORT = {
    "model": "claude-sonnet-5-6",
    "overall_field_accuracy": 0.9875,
    "total_input_tokens": 16_000,
    "total_output_tokens": 4_000,
    "documents": [{}] * 8,
}


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "docs", tmp_path / "docs")
    for name in ("README.md", "Makefile"):
        shutil.copy(ROOT / name, tmp_path / name)
    return tmp_path


def test_documentation_is_consistent() -> None:
    assert find_problems(ROOT) == []


@pytest.mark.parametrize(
    ("addition", "problem"),
    [
        ("[gone](docs/gone.md)", "README.md: broken link docs/gone.md"),
        ("[gone](docs/runbook.md#gone)", "README.md: no heading for link docs/runbook.md#gone"),
        ("Run `make coffee`.", "README.md: unknown command make coffee"),
        ("```bash\nmake coffee\n```", "README.md: unknown command make coffee"),
        ("We make sure of it. [web](https://example.com)", None),
    ],
)
def test_problems_are_found(copy: Path, addition: str, problem: str | None) -> None:
    readme = copy / "README.md"
    readme.write_text(f"{readme.read_text()}\n{addition}\n")
    assert find_problems(copy) == ([problem] if problem else [])


def test_pitch_page_keeps_its_markers_and_size(copy: Path) -> None:
    (copy / "docs" / "pitch-overview.md").write_text("word " * 901)
    assert len(find_problems(copy)) == 2


def render(copy: Path, monkeypatch: pytest.MonkeyPatch, **settings: str) -> str:
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    page = copy / "docs" / "pitch-overview.md"
    script = [sys.executable, "scripts/render_pitch_metrics.py"]
    arguments = ["--metrics", str(copy), "--page", str(page)]
    subprocess.run([*script, *arguments], cwd=ROOT, check=True, capture_output=True)
    return page.read_text()


def test_nothing_is_claimed_without_measurements(
    copy: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = render(copy, monkeypatch)
    assert f"<!-- metrics:start -->\n{NOT_MEASURED}\n<!-- metrics:end -->" in page
    assert "## Connecting your ERP" in page


def test_measured_figures_are_rendered(copy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (copy / "pitch_metrics.json").write_text(json.dumps(METRICS))
    (copy / "extraction_report.json").write_text(json.dumps(REPORT))
    prices = '{"claude-sonnet-5-6": {"input": 3.0, "output": 15.0}}'
    page = render(copy, monkeypatch, MODEL_PRICES_USD_PER_MTOK=prices, USD_INR_RATE="90")
    assert "first request: USD 0.0614 (INR 5.53)" in page
    assert "repeat request: USD 0.0213 (INR 1.92)" in page
    assert "correctly from the sample PDFs: 98.8%" in page
    assert "one PDF: USD 0.0135 (INR 1.22)" in page
    assert NOT_MEASURED not in page


def test_half_measured_page_says_what_is_missing(
    copy: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (copy / "pitch_metrics.json").write_text(
        json.dumps({"cost_per_first_request": None, "cost_per_repeat_request": None})
    )
    page = render(copy, monkeypatch)
    assert "first request: unknown, because no model price was configured" in page
    assert "Extraction accuracy: not yet measured" in page
