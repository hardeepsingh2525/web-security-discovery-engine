"""Browser abstraction: launch, context, navigation, screenshot, session (acceptance 3)."""

from __future__ import annotations

import pytest

from tests.conftest import PLAYWRIGHT_AVAILABLE
from wde.browser.driver import ChromiumDriver
from wde.browser.rate_limit import RateLimiter

pytestmark = pytest.mark.skipif(not PLAYWRIGHT_AVAILABLE, reason="Playwright browsers not installed")


async def test_chromium_launch_navigate_screenshot_session(fixture_server) -> None:
    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
    await driver.start({"headless": True, "locale": "en-US"})
    try:
        handle = await driver.context_for(role="admin")
        await driver.navigate(handle, fixture_server)
        assert "Identity Spike Fixture" in await handle.page.title()

        screenshot = await driver.screenshot(handle)
        assert screenshot[:8] == b"\x89PNG\r\n\x1a\n"  # valid PNG magic

        session = await driver.save_session(handle)
        assert isinstance(session, dict) and "cookies" in session
    finally:
        await driver.shutdown()


async def test_browser_context_requires_start() -> None:
    from wde.errors import BrowserError

    driver = ChromiumDriver()
    with pytest.raises(BrowserError, match="not started"):
        await driver.context_for(role="admin")


async def test_rate_limited_navigation_paces_requests(fixture_server) -> None:
    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=True, max_requests_per_second=1000, action_delay_ms=60))
    await driver.start({"headless": True})
    try:
        handle = await driver.context_for(role=None)
        await driver.navigate(handle, fixture_server)
        import time

        start = time.monotonic()
        await driver.navigate(handle, fixture_server)
        assert time.monotonic() - start >= 0.05
    finally:
        await driver.shutdown()
