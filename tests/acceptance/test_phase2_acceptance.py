"""Phase 2 acceptance criteria (plan.md §16 Phase 2).

1. Detect ordinary and custom interactive elements.
2. Detect newly inserted controls.
3. Identify elements across different discovery sources.
4. Preserve element identity across rescans.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from tests.conftest import PLAYWRIGHT_AVAILABLE
from wde.authentication.authenticator import Authenticator
from wde.browser.driver import ChromiumDriver
from wde.browser.rate_limit import RateLimiter
from wde.discovery.engine import DiscoveryEngine
from wde.discovery.registry import ElementRegistry
from wde.hierarchy.builder import HierarchyBuilder
from wde.state.models import Role

pytestmark = [
    pytest.mark.skipif(not PLAYWRIGHT_AVAILABLE, reason="Playwright browsers not installed"),
    pytest.mark.usefixtures("db_session"),
]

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
async def env(db_session, session_factory, make_engagement, app_server, monkeypatch, tmp_path):
    monkeypatch.setenv("WDE_FIXTURE_USER_USERNAME", "testuser")
    monkeypatch.setenv("WDE_FIXTURE_USER_PASSWORD", "testpass")
    record = await make_engagement()
    await db_session.commit()
    builder = HierarchyBuilder(db_session, record.id, record.target_url)
    role_row = (await db_session.execute(select(Role).where(Role.engagement_id == record.id))).scalars().one()

    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
    await driver.start({"headless": True})
    handle = await driver.context_for(role="user")
    auth = await Authenticator().login(handle, "user", dict(ROLE_CONFIG, login_url=app_server.login_url))
    assert auth.success
    await driver.navigate(handle, app_server.base_url + "/")
    await handle.page.wait_for_selector("#custom-controls")
    registry = ElementRegistry(db_session)
    engine = DiscoveryEngine(
        rescan_config={"debounce_ms": 250, "max_per_page": 12},
        enable_visual=False,
    )

    async def scan_and_persist():
        discovery = await engine.scan(handle.page)
        page_id = await builder.record_page(
            route=discovery.route, title=discovery.page_title, state_fingerprint=discovery.state_fingerprint
        )
        result = await registry.persist(page_id=page_id, role_id=role_row.id, elements=discovery.elements)
        await db_session.commit()
        return discovery, page_id, result

    yield type("Env", (), {
        "engine": engine, "handle": handle, "driver": driver, "page": handle.page,
        "scan_and_persist": scan_and_persist, "app_server": app_server,
    })
    await driver.shutdown()


async def test_ac1_ordinary_and_custom_elements_detected(env) -> None:
    discovery, _, _ = await env.scan_and_persist()
    by_aria = {e.observation.get("ariaLabel") for e in discovery.elements}
    by_text = {e.observation.get("text") for e in discovery.elements}

    ordinary = {"Create Resource (JSON)", "Submit Form (urlencoded)", "Search", "Expire session"}
    assert ordinary <= by_text
    custom = {"Icon action", "Zoom level", "Editor"}  # div/span non-standard interactive elements
    assert custom <= by_aria


async def test_ac2_newly_inserted_controls_detected(env) -> None:
    discovery_before, _, result_before = await env.scan_and_persist()
    assert not any((e.observation.get("ariaLabel") or "").startswith("Dynamic action")
                   for e in discovery_before.elements)

    await env.page.click("#btn-add-dynamic")
    report = await env.engine.mutations.wait_for_changes(env.page, timeout_ms=3000)
    assert report.rescan_triggered

    discovery_after, page_id, result_after = await env.scan_and_persist()
    dynamic = [e for e in discovery_after.elements
               if (e.observation.get("ariaLabel") or "").startswith("Dynamic action")]
    assert len(dynamic) == 1
    assert result_after.created >= 1  # the new control reached the persistent ledger


async def test_ac3_elements_identified_across_discovery_sources(env) -> None:
    discovery, _, _ = await env.scan_and_persist()

    merged = next(e for e in discovery.elements if e.observation.get("ariaLabel") == "Icon action")
    assert {"dom", "a11y"} <= merged.sources

    a11y_only = next(e for e in discovery.elements if e.observation.get("text") == "More info")
    assert "a11y" in a11y_only.sources

    await env.page.click("#btn-search")
    await env.page.wait_for_timeout(150)
    discovery2, _, _ = await env.scan_and_persist()
    searched = next(e for e in discovery2.elements if e.observation.get("text") == "Search")
    assert "event" in searched.sources


async def test_ac4_identity_preserved_across_rescans(env) -> None:
    discovery1, page_id, result1 = await env.scan_and_persist()
    discovery2, _, result2 = await env.scan_and_persist()

    identities1 = {e.observation.get("ariaLabel") or e.observation.get("text"): e.identity_hash
                   for e in discovery1.elements}
    identities2 = {e.observation.get("ariaLabel") or e.observation.get("text"): e.identity_hash
                   for e in discovery2.elements}
    assert identities1 == identities2

    # and the persisted rows keep their primary keys
    assert result2.created == 0 and result2.known == len(discovery2.elements)
    for identity, row_id in result2.element_rows.items():
        assert result1.element_rows[identity] == row_id
