"""Live multi-layer discovery against the application fixture (Module C)."""

from __future__ import annotations

import pytest

from tests.conftest import PLAYWRIGHT_AVAILABLE
from wde.authentication.authenticator import Authenticator
from wde.browser.driver import ChromiumDriver
from wde.browser.rate_limit import RateLimiter
from wde.discovery.engine import DiscoveryEngine

pytestmark = pytest.mark.skipif(not PLAYWRIGHT_AVAILABLE, reason="Playwright browsers not installed")

ROLE_CONFIG = {
    "credentials_ref": "WDE_FIXTURE_USER",
    "login_url": "SET_BY_TEST",
    "selectors": {
        "username": "input[name='username']",
        "password": "input[name='password']",
        "submit": "button[type='submit']",
    },
    "success_indicator": "text=Resource Workspace",
}


@pytest.fixture
async def driver():
    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
    await driver.start({"headless": True})
    yield driver
    await driver.shutdown()


@pytest.fixture
async def authed(driver, app_server, monkeypatch):
    monkeypatch.setenv("WDE_FIXTURE_USER_USERNAME", "testuser")
    monkeypatch.setenv("WDE_FIXTURE_USER_PASSWORD", "testpass")
    handle = await driver.context_for(role="user")
    result = await Authenticator().login(handle, "user", dict(ROLE_CONFIG, login_url=app_server.login_url))
    assert result.success
    await driver.navigate(handle, app_server.base_url + "/")
    await handle.page.wait_for_selector("#custom-controls")
    return handle


async def test_ordinary_and_custom_elements_detected(authed) -> None:
    engine = DiscoveryEngine(enable_visual=False)
    discovery = await engine.scan(authed.page)
    by_aria = {e.observation.get("ariaLabel"): e for e in discovery.elements}
    by_text = {e.observation.get("text"): e for e in discovery.elements}

    # ordinary elements
    assert "Create Resource (JSON)" in by_text
    assert any(e.observation["tag"] == "input" and e.observation["nameAttr"] == "attachment"
               for e in discovery.elements)
    # custom interactive elements (div/span, non-standard tags)
    assert "Icon action" in by_aria and by_aria["Icon action"].observation["tag"] == "div"
    assert "Zoom level" in by_aria and by_aria["Zoom level"].observation["tag"] == "div"
    assert "Text-ish action" in by_text and by_text["Text-ish action"].observation["tag"] == "span"
    assert "Editor" in by_aria and by_aria["Editor"].observation["tag"] == "div"


async def test_accessibility_source_finds_summary_missed_by_dom_selectors(authed) -> None:
    engine = DiscoveryEngine(enable_visual=False)
    discovery = await engine.scan(authed.page)
    summary_el = next((e for e in discovery.elements if e.observation.get("text") == "More info"), None)
    assert summary_el is not None, "a11y scanner missed the <summary> disclosure"
    assert "a11y" in summary_el.sources


async def test_elements_identified_across_sources_merged(authed) -> None:
    engine = DiscoveryEngine(enable_visual=False)
    discovery = await engine.scan(authed.page)
    icon = next(e for e in discovery.elements if e.observation.get("ariaLabel") == "Icon action")
    assert {"dom", "a11y"} <= icon.sources  # both sources saw the same element, merged into one
    assert not icon.collision


async def test_event_instrumentation_corroborates_clicked_element(authed) -> None:
    engine = DiscoveryEngine(enable_visual=False)
    await engine.scan(authed.page)
    # instrumentation installs at first scan; login clicks predate it, so an
    # empty first batch is expected — corroboration happens on the next scan
    await authed.page.click("#btn-search")
    await authed.page.wait_for_timeout(150)
    second = await engine.scan(authed.page)
    assert any(ev.get("type") == "click" and ev.get("text") == "Search" for ev in second.events)
    searched = next(e for e in second.elements if e.observation.get("text") == "Search")
    assert "event" in searched.sources


async def test_newly_inserted_control_detected_via_mutation_watcher(authed) -> None:
    engine = DiscoveryEngine(rescan_config={"debounce_ms": 250, "max_per_page": 12}, enable_visual=False)
    before = await engine.scan(authed.page)
    assert not any((e.observation.get("ariaLabel") or "").startswith("Dynamic action") for e in before.elements)

    await authed.page.click("#btn-add-dynamic")
    report = await engine.mutations.wait_for_changes(authed.page, timeout_ms=3000)
    assert report.rescan_triggered, "mutation watcher did not trigger a rescan"
    assert report.drained

    after = await engine.scan(authed.page)
    dynamic = [e for e in after.elements if (e.observation.get("ariaLabel") or "").startswith("Dynamic action")]
    assert len(dynamic) == 1
    assert dynamic[0].observation["tag"] == "div"


async def test_identity_preserved_across_rescans(authed) -> None:
    engine = DiscoveryEngine(enable_visual=False)
    first = await engine.scan(authed.page)
    second = await engine.scan(authed.page)
    first_by_aria = {e.observation.get("ariaLabel") or e.observation.get("text"): e for e in first.elements}
    second_by_aria = {e.observation.get("ariaLabel") or e.observation.get("text"): e for e in second.elements}
    assert first_by_aria.keys() == second_by_aria.keys()
    for key, el1 in first_by_aria.items():
        assert el1.identity_hash == second_by_aria[key].identity_hash, f"identity drifted for {key}"


async def test_state_fingerprint_distinguishes_surface_and_navigation(driver, authed, app_server) -> None:
    engine = DiscoveryEngine(enable_visual=False)
    base = await engine.scan(authed.page)

    # surface change: inserting a control must change the state
    await authed.page.click("#btn-add-dynamic")
    await authed.page.wait_for_selector("[data-dyn='1']")
    changed = await engine.scan(authed.page)
    assert base.state_fingerprint != changed.state_fingerprint

    # return to the original surface (reload) → same state again (branch dedup)
    await driver.navigate(authed, app_server.base_url + "/")
    await authed.page.wait_for_selector("#custom-controls")
    restored = await engine.scan(authed.page)
    assert restored.state_fingerprint == base.state_fingerprint

    # navigation: a different route is a different state
    await driver.navigate(authed, app_server.base_url + "/frame")
    frame_page = await engine.scan(authed.page)
    assert frame_page.state_fingerprint != base.state_fingerprint


async def test_visual_interface_merges_and_reports_uncertain(authed) -> None:
    from playwright.async_api import async_playwright  # noqa: F401 (context import clarity)

    page = authed.page
    icon = page.locator("#custom-icon")
    box = await icon.bounding_box()

    async def fake_vision(screenshot: bytes) -> list[dict]:
        assert screenshot[:8] == b"\x89PNG\r\n\x1a\n"  # a real screenshot reached the interface
        return [
            {"x": box["x"], "y": box["y"], "w": box["width"], "h": box["height"], "label": "icon"},
            {"x": 5, "y": 5, "w": 20, "h": 20, "label": "background-noise"},  # resolves to body
        ]

    engine = DiscoveryEngine(vision=fake_vision, enable_a11y=False)
    discovery = await engine.scan(page)
    assert discovery.visual_report is not None
    assert discovery.visual_report.boxes == 2
    icon_el = next(e for e in discovery.elements if e.observation.get("ariaLabel") == "Icon action")
    assert "visual" in icon_el.sources
    assert len(discovery.visual_report.uncertain) == 1  # background box: uncertain, never merged


async def test_page_summary_bounded(authed) -> None:
    engine = DiscoveryEngine(enable_visual=False)
    discovery = await engine.scan(authed.page)
    assert discovery.page_summary["route"].startswith("/")
    assert discovery.page_summary["element_count"] == len(discovery.elements)
    assert discovery.page_summary["state_fingerprint"] == discovery.state_fingerprint
    assert "omitted_count" in discovery.page_summary


async def test_mutation_budget_enforced(authed) -> None:
    engine = DiscoveryEngine(rescan_config={"debounce_ms": 100, "max_per_page": 2}, enable_visual=False)
    await engine.scan(authed.page)
    # generate more mutations than the per-page buffer budget
    await authed.page.evaluate(
        "() => { for (let i = 0; i < 30; i++) { const d = document.createElement('div'); "
        "d.setAttribute('role','button'); document.body.appendChild(d); } }"
    )
    report = await engine.mutations.wait_for_changes(authed.page, timeout_ms=3000)
    assert report.budget_exhausted
    assert not report.rescan_triggered  # exhausted budget blocks further rescans
    assert engine.mutations.rescan_count == 0
