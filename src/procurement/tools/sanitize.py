"""Cleaning of tool results. Everything a tool returns is untrusted data."""

import json
import re
from typing import Any

MAX_PROMPT_CHARS = 8000

_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[@-Z\\-_])")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2069]")
_FRAME_TAG = re.compile(r"<(?=/?\s*tool_result)", re.IGNORECASE)
_SUSPICIOUS = re.compile(
    r"(?:ignore|disregard|forget|override)\b.{0,40}\b(?:instructions?|prompts?|rules)"
    r"|you are now\b|system prompt",
    re.IGNORECASE | re.DOTALL,
)


def strip_control(value: Any) -> Any:
    """Remove control, ANSI and invisible formatting characters from every string in a value."""
    if isinstance(value, str):
        return _CONTROL.sub("", _ANSI.sub("", value))
    if isinstance(value, list):
        return [strip_control(item) for item in value]
    if isinstance(value, dict):
        return {strip_control(key): strip_control(item) for key, item in value.items()}
    return value


def parse_json(text: str) -> Any:
    """Return the cleaned JSON value, or None when the text is not JSON."""
    try:
        return strip_control(json.loads(text))
    except ValueError:
        return None


def frame(name: str, text: str) -> str:
    """Return the only form of a tool result that may be placed in a prompt."""
    text = _FRAME_TAG.sub("&lt;", text)
    if len(text) > MAX_PROMPT_CHARS:
        shown = text[:MAX_PROMPT_CHARS]
        text = f"{shown}\n[truncated: first {MAX_PROMPT_CHARS} of {len(text)} characters]"
    return f"<tool_result name={json.dumps(name)}>\n{text}\n</tool_result>"


def looks_like_injection(text: str) -> bool:
    """A hint for the log only: protection comes from the framing and the lack of write tools."""
    return _SUSPICIOUS.search(text) is not None
