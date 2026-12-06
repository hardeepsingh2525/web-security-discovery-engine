"""Rate limiter pacing behaviour (D-006)."""

from __future__ import annotations

import time

from wde.browser.rate_limit import RateLimiter


async def test_disabled_limiter_is_passthrough() -> None:
    limiter = RateLimiter(enabled=False, max_requests_per_second=0.001, action_delay_ms=1000)
    start = time.monotonic()
    for _ in range(3):
        await limiter.acquire()
    assert time.monotonic() - start < 0.05


async def test_enabled_limiter_enforces_min_action_delay() -> None:
    limiter = RateLimiter(enabled=True, max_requests_per_second=1000, action_delay_ms=60)
    await limiter.acquire()
    start = time.monotonic()
    await limiter.acquire()
    elapsed = time.monotonic() - start
    assert elapsed >= 0.05  # ~60ms enforced


async def test_token_bucket_enforces_rate() -> None:
    limiter = RateLimiter(enabled=True, max_requests_per_second=50, action_delay_ms=0)
    start = time.monotonic()
    for _ in range(100):  # far above 50 rps
        await limiter.acquire()
    elapsed = time.monotonic() - start
    assert elapsed >= 0.5  # 100 calls at 50 rps ≈ at least ~0.5s of bucket refill
