"""Check the documentation against the repository: commands, links, diagrams and the pitch page."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIN_DIAGRAMS = 5
MAX_PITCH_WORDS = 900
METRICS_START = "<!-- metrics:start -->"
METRICS_END = "<!-- metrics:end -->"

_TARGET = re.compile(r"^([a-z][a-z-]*):(?!=)", re.MULTILINE)
# Commands appear in code only: "make sure" in a sentence is not one.
_CODE = re.compile(r"```.*?```|`[^`\n]+`", re.DOTALL)
_MAKE = re.compile(r"(?:^|[`\s])make ([a-z][a-z-]*)")
_LINK = re.compile(r"\]\(([^)\s]+)\)")


def _anchor(heading: str) -> str:
    """The anchor GitHub gives a heading."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def _link_problem(page: Path, link: str) -> str | None:
    if re.match(r"[a-z]+:", link):
        return None
    path, _, anchor = link.partition("#")
    target = page.parent / path if path else page
    if not target.exists():
        return f"broken link {link}"
    headings = re.findall(r"^#+ (.+)$", target.read_text(), re.MULTILINE) if anchor else []
    if anchor and anchor not in map(_anchor, headings):
        return f"no heading for link {link}"
    return None


def find_problems(root: Path) -> list[str]:
    targets = set(_TARGET.findall((root / "Makefile").read_text()))
    pages = [root / "README.md", *sorted((root / "docs").glob("*.md"))]
    problems = []
    diagrams = 0
    for page in pages:
        content = page.read_text()
        diagrams += content.count("```mermaid")
        found = [
            f"unknown command make {target}"
            for code in _CODE.findall(content)
            for target in _MAKE.findall(code)
            if target not in targets
        ]
        found += filter(None, (_link_problem(page, link) for link in _LINK.findall(content)))
        problems += [f"{page.relative_to(root)}: {problem}" for problem in found]
    if diagrams < MIN_DIAGRAMS:
        problems.append(f"{diagrams} diagrams, expected at least {MIN_DIAGRAMS}")

    pitch = (root / "docs" / "pitch-overview.md").read_text()
    if not 0 <= pitch.find(METRICS_START) < pitch.find(METRICS_END):
        problems.append("docs/pitch-overview.md: the metrics markers are missing")
    if (words := len(pitch.split())) > MAX_PITCH_WORDS:
        problems.append(f"docs/pitch-overview.md: {words} words, at most {MAX_PITCH_WORDS}")
    return problems


if __name__ == "__main__":
    found = find_problems(ROOT)
    for problem in found:
        print(problem, file=sys.stderr)
    if found:
        sys.exit(1)
    print("documentation is consistent")
