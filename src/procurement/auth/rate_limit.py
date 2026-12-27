"""Fixed-window login limiter kept in process memory.

This is sound because the api always runs as one process (the run engine requires it too).
"""

import math
import time
from collections.abc import Callable

WINDOW_S = 60.0


class LoginRateLimiter:
    def __init__(self, limit: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._limit = limit
        self._clock = clock
        self._windows: dict[str, tuple[float, int]] = {}

    def retry_after(self, client: str) -> int | None:
        """Count one attempt; return the seconds to wait when the client is over the limit."""
        now = self._clock()
        self._windows = {
            key: window for key, window in self._windows.items() if now - window[0] < WINDOW_S
        }
        started, count = self._windows.get(client, (now, 0))
        self._windows[client] = (started, count + 1)
        if count < self._limit:
            return None
        return math.ceil(started + WINDOW_S - now)
