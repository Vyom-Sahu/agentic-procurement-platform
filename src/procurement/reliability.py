"""The only tool-retry mechanism used by worker nodes."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from langchain_core.tools import ToolException

from procurement.config import get_settings

NON_RETRYABLE = frozenset(
    {
        "guard_rejected",
        "not_found",
        "extraction_failed",
        "unsupported_in_fake_mode",
        "statement_timeout",
    }
)


@dataclass(frozen=True)
class RetryOutcome[T]:
    ok: bool
    value: T | None
    error: Exception | None
    attempts: int


async def call_with_retry[T](
    fn: Callable[[], Awaitable[T]],
    *,
    attempts: int | None = None,
    retry_on: tuple[type[Exception], ...] = (ToolException,),
    backoff_s: float | None = None,
) -> RetryOutcome[T]:
    """Call fn with bounded exponential backoff.

    Exhausting the attempts returns ok=False; exceptions outside retry_on propagate at once.
    """
    settings = get_settings()
    limit = settings.tool_retry_attempts if attempts is None else attempts
    delay = settings.tool_retry_backoff_s if backoff_s is None else backoff_s
    attempt = 1
    while True:
        try:
            return RetryOutcome(ok=True, value=await fn(), error=None, attempts=attempt)
        except retry_on as error:
            if getattr(error, "error_type", None) in NON_RETRYABLE or attempt >= limit:
                return RetryOutcome(ok=False, value=None, error=error, attempts=attempt)
        await asyncio.sleep(delay * 2 ** (attempt - 1))
        attempt += 1
