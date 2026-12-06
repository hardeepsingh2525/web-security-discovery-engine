"""Phase 3 acceptance criteria (plan.md §16 Phase 3, Module G).

1. Detect controls below the initial viewport.
2. Detect nested scrollable content.
3. Discover dynamically loaded content.
4. Report incomplete or exhausted scrolling accurately.
"""

from __future__ import annotations

import pytest

from tests.conftest import PLAYWRIGHT_AVAILABLE
from wde.browser.driver import ChromiumDriver
from wde.browser.rate_limit import RateLimiter
from wde.discovery.engine import DiscoveryEngine
from wde.scrolling.engine import STATUS_EXHAUSTED, STATUS_LIMITED, STATUS_PARTIAL, ScrollingEngine

pytestmark = pytest.mark.skipif(not PLAYWRIGHT_AVAILABLE, reason="Playwright browsers not installed")

FAST = {"settle_ms": 120, "stabilize_passes": 2}


@pytest.fixture
async def driver():
    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
    await driver.start({"headless": True})
    yield driver
    await driver.shutdown()


async def _explore(driver, app_server, path, **engine_kwargs):
    handle = await driver.context_for(role=None)
    await driver.navigate(handle, app_server.base_url + path)
    await handle.page.wait_for_load_state("domcontentloaded")
    discovery = DiscoveryEngine(enable_visual=False, enable_a11y=False)
    engine = ScrollingEngine(discovery, **{**FAST, **engine_kwargs})
    return await engine.explore_page(handle.page)


async def test_ac1_controls_below_initial_viewport(driver, app_server) -> None:
    discovery, report = await _explore(driver, app_server, "/long")
    texts = {e.observation.get("text") for e in discovery.elements}
    assert {"Section 8 action", "Section 12 action"} <= texts  # several viewports down
    assert report.scroll_status == STATUS_EXHAUSTED
    assert report.new_elements_after_scroll > 0


async def test_ac2_nested_scrollable_content_detected(driver, app_server) -> None:
    discovery, report = await _explore(driver, app_server, "/long")
    texts = {e.observation.get("text") for e in discovery.elements}
    assert {"Inner action A", "Inner action B", "Inner action C"} <= texts

    # the virtualized container produced its own exploration record with
    # elements attributable to its inner scrolling
    virt = next((c for c in report.containers if c.scroll_iterations > 0 and c.elements_found > 0), None)
    assert virt is not None
    items = [e for e in discovery.elements
             if (e.observation.get("ariaLabel") or "").startswith("Item ")]
    assert len(items) >= 40  # only ~12 existed in the DOM at any instant


async def test_ac3_dynamically_loaded_content_discovered(driver, app_server) -> None:
    discovery, report = await _explore(driver, app_server, "/long")
    texts = {e.observation.get("text") for e in discovery.elements}
    assert "Lazy action" in texts  # IntersectionObserver-loaded section
    feed = [e for e in discovery.elements
            if (e.observation.get("ariaLabel") or "").startswith("Feed item")]
    assert len(feed) >= 20  # infinite-scroll items appended during exploration


async def test_ac4_completion_reported_accurately(driver, app_server) -> None:
    # exhausted: bottom reached and stabilized
    discovery, report = await _explore(driver, app_server, "/long")
    assert report.scroll_status == STATUS_EXHAUSTED and report.limited_reason is None

    # exhausted: nothing below the fold
    discovery, report = await _explore(driver, app_server, "/frame")
    assert report.scroll_status == STATUS_EXHAUSTED
    assert report.scroll_iterations == 0

    # limited: iteration cap hit before the bottom
    discovery, report = await _explore(driver, app_server, "/long", max_scrolls=2)
    assert report.scroll_status == STATUS_LIMITED
    assert "max scroll" in (report.limited_reason or "")
    assert report.scroll_iterations == 2

    # partial: scroll progress stalled before the bottom (scroll hijacking)
    discovery, report = await _explore(driver, app_server, "/stuck")
    assert report.scroll_status == STATUS_PARTIAL
    assert "stopped advancing" in (report.limited_reason or "")
