"""Redaction of credential values, matched by exact key name so token counts survive."""

import re
from typing import Any

REDACTED = "***REDACTED***"
_SENSITIVE = re.compile(
    r"^(.*_)?(password|passwd|secret|api_?key|token|access_token|refresh_token|id_token|auth_token"
    r"|authorization|cookie|set_cookie|credential|credentials)$"
)


def redact(value: Any) -> Any:
    """Return a copy with the value of every credential-named key replaced."""
    if isinstance(value, dict):
        return {
            key: REDACTED
            if _SENSITIVE.fullmatch(str(key).lower().replace("-", "_"))
            else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact(item) for item in value]
    return value
