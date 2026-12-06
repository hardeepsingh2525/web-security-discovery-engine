"""Rate limiting for browser actions (D-006, plan.md §9 Load and rate limiting).

One enforcement point wraps every browser action. Enabled/false is the
configuration switch for fully unthrottled execution.
"""

from __future__ import annotations

import asyncio
import time


class RateLimiter:
    """Token bucket + minimum inter-action delay."""

    def __init__(
        self,
        *,
        enabled: bool,
        max_requests_per_second: float = 5.0,
        action_delay_ms: int = 750,
    ) -> None:
        self.enabled = enabled
        self.rate = max_requests_per_second
        self.min_delay_s = action_delay_ms / 1000.0
        self._tokens = max_requests_per_second  # start with a full second of budget
        self._last_refill = time.monotonic()
        self._last_action = 0.0
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        if not self.enabled:
            return
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_refill
            self._tokens = min(self.rate, self._tokens + elapsed * self.rate)
            self._last_refill = now

            while self._tokens < 1.0:
                deficit = 1.0 - self._tokens
                wait = deficit / self.rate
                await asyncio.sleep(wait)
                now = time.monotonic()
                self._tokens = min(self.rate, self._tokens + (now - self._last_refill) * self.rate)
                self._last_refill = now
            self._tokens -= 1.0

            since_last = now - self._last_action
            if since_last < self.min_delay_s:
                await asyncio.sleep(self.min_delay_s - since_last)
            self._last_action = time.monotonic()
