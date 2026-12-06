"""ElementRegistry persistence: identity preserved across rescans, collision surfacing."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from tests.conftest import PLAYWRIGHT_AVAILABLE
from wde.authentication.authenticator import Authenticator
from wde.browser.driver import ChromiumDriver
from wde.browser.rate_limit import RateLimiter
from wde.discovery.engine import DiscoveryEngine
from wde.discovery.registry import ElementRegistry
from wde.hierarchy.builder import HierarchyBuilder
from wde.state.models import InteractiveElement, Role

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
async def scanned_page(db_session, session_factory, make_engagement, app_server, monkeypatch):
    monkeypatch.setenv("WDE_FIXTURE_USER_USERNAME", "testuser")
    monkeypatch.setenv("WDE_FIXTURE_USER_PASSWORD", "testpass")
    record = await make_engagement()
    await db_session.commit()

    builder = HierarchyBuilder(db_session, record.id, record.target_url)
    role_row = (
        await db_session.execute(select(Role).where(Role.engagement_id == record.id))
    ).scalars().one()

    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
    await driver.start({"headless": True})
    handle = await driver.context_for(role="user")
    auth = await Authenticator().login(handle, "user", dict(ROLE_CONFIG, login_url=app_server.login_url))
    assert auth.success
    await driver.navigate(handle, app_server.base_url + "/")
    await handle.page.wait_for_selector("#custom-controls")

    engine = DiscoveryEngine(enable_visual=False)
    discovery = await engine.scan(handle.page)
    page_id = await builder.record_page(
        route=discovery.route, title=discovery.page_title, state_fingerprint=discovery.state_fingerprint
    )
    registry = ElementRegistry(db_session)
    yield db_session, session_factory, registry, page_id, role_row.id, discovery, driver, handle, builder, record
    await driver.shutdown()


async def test_persist_creates_and_rescan_preserves_row_identity(scanned_page) -> None:
    db_session, session_factory, registry, page_id, role_id, discovery, driver, handle, builder, record = scanned_page
    first = await registry.persist(page_id=page_id, role_id=role_id, elements=discovery.elements)
    await db_session.commit()
    assert first.created == len(discovery.elements)
    assert first.known == 0

    second_scan = await DiscoveryEngine(enable_visual=False).scan(handle.page)
    second = await registry.persist(page_id=page_id, role_id=role_id, elements=second_scan.elements)
    await db_session.commit()
    assert second.created == 0
    assert second.known == len(second_scan.elements)
    for identity, row_id in second.element_rows.items():
        assert first.element_rows[identity] == row_id  # identity preserved across rescans

    async with session_factory() as reader:
        rows = (await reader.execute(
            select(InteractiveElement).where(InteractiveElement.page_id == page_id)
        )).scalars().all()
    assert len(rows) == len(discovery.elements)  # no duplicate rows


async def test_sources_merge_across_scans(scanned_page) -> None:
    db_session, session_factory, registry, page_id, role_id, discovery, driver, handle, builder, record = scanned_page
    await registry.persist(page_id=page_id, role_id=role_id, elements=discovery.elements)
    await db_session.commit()

    from wde.discovery.reconcile import DiscoveredElement

    icon = next(e for e in discovery.elements if e.observation.get("ariaLabel") == "Icon action")
    a11y_only = DiscoveredElement(observation=dict(icon.observation), identity_hash=icon.identity_hash,
                                  sources={"a11y"})
    await registry.persist(page_id=page_id, role_id=role_id, elements=[a11y_only])
    await db_session.commit()

    async with session_factory() as reader:
        row = (await reader.execute(
            select(InteractiveElement).where(
                InteractiveElement.page_id == page_id,
                InteractiveElement.role_id == role_id,
                InteractiveElement.identity_hash == icon.identity_hash,
            )
        )).scalars().one()
    assert {"dom", "a11y"} <= set(row.discovery_sources)


async def test_collision_recorded_as_uncertain_not_merged(scanned_page) -> None:
    db_session, session_factory, registry, page_id, role_id, discovery, driver, handle, builder, record = scanned_page
    from wde.discovery.reconcile import DiscoveredElement

    obs_a = dict(next(e.observation for e in discovery.elements if e.observation.get("text") == "Search"))
    obs_b = dict(obs_a)
    obs_b["text"] = "Search (structurally different)"  # same identity hash, different structure
    shared_identity = "forced-collision-" + uuid.uuid4().hex[:8]
    element_a = DiscoveredElement(observation=obs_a, identity_hash=shared_identity, sources={"dom"})
    element_b = DiscoveredElement(observation=obs_b, identity_hash=shared_identity, sources={"dom"})

    result = await registry.persist(page_id=page_id, role_id=role_id, elements=[element_a, element_b])
    await db_session.commit()
    assert result.created == 1
    assert result.collisions == 1
    assert shared_identity in result.uncertain_hashes

    async with session_factory() as reader:
        rows = (await reader.execute(
            select(InteractiveElement).where(InteractiveElement.identity_hash == shared_identity)
        )).scalars().all()
    assert len(rows) == 1  # one row; the collision never created a duplicate or overwrote
    assert "Search (structurally different)" not in (rows[0].selector_candidates or {}).get("element_key", "")
