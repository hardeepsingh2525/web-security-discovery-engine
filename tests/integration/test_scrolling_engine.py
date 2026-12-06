"""Live scrolling engine behaviour against /long and /stuck fixture pages."""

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
    await driver.start if False else None
    handle = await driver.context_for(role=None)
    await driver.navigate(handle, app_server.base_url + path)
    await handle.page.wait_for_load_state("domcontentloaded")
    discovery = DiscoveryEngine(enable_visual=False, enable_a11y=False)
    engine = ScrollingEngine(discovery, **{**FAST, **engine_kwargs})
    return handle, await engine.explore_page(handle.page)


async def test_below_fold_controls_discovered(driver, app_server) -> None:
    handle, (discovery, report) = await _explore(driver, app_server, "/long")
    try:
        texts = {e.observation.get("text") for e in discovery.elements}
        # sections 1-2 sit near the fold; 8-12 are far below it
        assert {"Section 1 action", "Section 8 action", "Section 12 action"} <= texts
        assert report.scroll_status == STATUS_EXHAUSTED
        assert report.scroll_iterations >= 5
        assert report.new_elements_after_scroll > 0
    finally:
        await driver.shutdown()


async def test_nested_scroll_container_explored_with_record(driver, app_server) -> None:
    handle, (discovery, report) = await _explore(driver, app_server, "/long")
    try:
        texts = {e.observation.get("text") for e in discovery.elements}
        # Inner action B/C only enter the viewport by scrolling inside the container
        assert {"Inner action A", "Inner action B", "Inner action C"} <= texts
        containers = [c for c in report.containers if c.container_tag == "div"]
        assert containers, "no nested container record produced"
        inner = next((c for c in containers if c.scroll_iterations > 0), None)
        assert inner is not None
        assert inner.scroll_status == STATUS_EXHAUSTED
        # elements_found counts NEW elements attributed to the container's own
        # exploration; the inner buttons were already visible to the main pass,
        # so zero is the honest number here
        assert inner.elements_found == 0
    finally:
        await driver.shutdown()


async def test_lazy_loaded_content_discovered(driver, app_server) -> None:
    handle, (discovery, report) = await _explore(driver, app_server, "/long")
    try:
        assert any(e.observation.get("text") == "Lazy action" for e in discovery.elements)
    finally:
        await driver.shutdown()


async def test_infinite_scroll_feed_collected_up_to_cap(driver, app_server) -> None:
    handle, (discovery, report) = await _explore(driver, app_server, "/long")
    try:
        feed = [e for e in discovery.elements
                if (e.observation.get("ariaLabel") or "").startswith("Feed item")]
        numbers = sorted(int(e.observation["ariaLabel"].split()[-1]) for e in feed)
        assert len(feed) >= 20
        assert numbers[0] == 1  # union across passes starts at the top of the feed
    finally:
        await driver.shutdown()


async def test_virtualized_list_items_collected_across_scroll_positions(driver, app_server) -> None:
    handle, (discovery, report) = await _explore(driver, app_server, "/long")
    try:
        items = [e for e in discovery.elements
                 if (e.observation.get("ariaLabel") or "").startswith("Item ")]
        numbers = {int(e.observation["ariaLabel"].split()[-1]) for e in items}
        # only ~12 items exist in the DOM at any instant; the union must span the list
        assert len(numbers) >= 40
        assert min(numbers) <= 3 and max(numbers) >= 60  # union covers early and late ranges
        virt_container = next((c for c in report.containers
                               if c.scroll_iterations > 0 and c.elements_found > 0), None)
        assert virt_container is not None  # virtualized items are attributable to container scrolling
    finally:
        await driver.shutdown()


async def test_pagination_controls_detected(driver, app_server) -> None:
    handle, (discovery, report) = await _explore(driver, app_server, "/long")
    try:
        assert len(report.paginators) >= 2  # rel=next + aria "Page 2" at minimum
        paginated_texts = {e.observation.get("text") for e in discovery.elements
                           if e.identity_hash in report.paginators}
        assert "Next" in paginated_texts
        assert "Sign out" not in paginated_texts
    finally:
        await driver.shutdown()


async def test_limited_status_reported_when_cap_hit(driver, app_server) -> None:
    handle, (discovery, report) = await _explore(driver, app_server, "/long", max_scrolls=2)
    try:
        assert report.scroll_status == STATUS_LIMITED
        assert report.limited_reason
        assert report.scroll_iterations == 2
    finally:
        await driver.shutdown()


async def test_partial_status_reported_when_scroll_refuses_to_advance(driver, app_server) -> None:
    handle, (discovery, report) = await _explore(driver, app_server, "/stuck")
    try:
        assert report.scroll_status == STATUS_PARTIAL
        assert report.limited_reason is not None
        assert report.scroll_iterations < 40  # did not silently exhaust
    finally:
        await driver.shutdown()


async def test_exhausted_short_page(driver, app_server) -> None:
    handle, (discovery, report) = await _explore(driver, app_server, "/frame")
    try:
        assert report.scroll_status == STATUS_EXHAUSTED
        assert report.scroll_iterations == 0  # nothing below the fold
    finally:
        await driver.shutdown()
