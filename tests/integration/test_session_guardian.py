"""SessionGuardian: detection and reactions (D-012)."""

from __future__ import annotations

import uuid

import pytest

from tests.conftest import PLAYWRIGHT_AVAILABLE
from wde.authentication.authenticator import Authenticator
from wde.authentication.session_guardian import GuardianConfig, SessionGuardian, SessionVerdict
from wde.browser.driver import ChromiumDriver
from wde.browser.rate_limit import RateLimiter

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
    return handle


def test_pure_detection() -> None:
    guardian = SessionGuardian(None, None, Authenticator())
    assert guardian.check_response(200, "http://x/api/poll") is SessionVerdict.OK
    assert guardian.check_response(401, "http://x/api/poll") is SessionVerdict.REAUTH_REQUIRED
    assert guardian.check_response(403, "http://x/api/poll") is SessionVerdict.REAUTH_REQUIRED
    assert guardian.check_response(200, "http://x/login") is SessionVerdict.REAUTH_REQUIRED
    assert guardian.check_response(None, "https://x/session/new") is SessionVerdict.REAUTH_REQUIRED


def test_custom_status_and_patterns() -> None:
    guardian = SessionGuardian(None, None, Authenticator(),
                               GuardianConfig(unauthorized_statuses=(419,), login_path_patterns=("/auth",)))
    assert guardian.check_response(401, "http://x/api") is SessionVerdict.OK
    assert guardian.check_response(419, "http://x/api") is SessionVerdict.REAUTH_REQUIRED
    assert guardian.check_response(None, "https://x/auth") is SessionVerdict.REAUTH_REQUIRED


async def test_expiry_detected_and_reauthenticated(driver, authed, app_server) -> None:
    guardian = SessionGuardian(None, None, Authenticator())
    await authed.page.evaluate("fetch('/api/expire', {method:'POST'})")
    await driver.navigate(authed, app_server.base_url + "/")  # session dead → app redirects to /login

    verdict = await guardian.handle(
        authed, role_id=uuid.uuid4(), role_config=dict(ROLE_CONFIG, login_url=app_server.login_url)
    )
    assert verdict is SessionVerdict.OK
    assert "Resource Workspace" in await authed.page.title()  # back inside the app


async def test_auto_reauth_disabled_pauses(driver, authed, app_server) -> None:
    guardian = SessionGuardian(None, None, Authenticator(),
                               GuardianConfig(auto_reauth=False))
    await authed.page.evaluate("fetch('/api/expire', {method:'POST'})")
    await driver.navigate(authed, app_server.base_url + "/")  # lands on /login
    assert "/login" in authed.page.url  # detection precondition
    verdict = await guardian.handle(
        authed, role_id=uuid.uuid4(), role_config=dict(ROLE_CONFIG, login_url=app_server.login_url)
    )
    assert verdict is SessionVerdict.PAUSE_REQUIRED  # human intervention path


async def test_guardian_records_session_events(db_session, make_engagement, driver, authed, app_server) -> None:
    from sqlalchemy import select

    from wde.state.models import Role, SessionEvent

    record = await make_engagement()
    role_row = (await db_session.execute(select(Role).where(Role.engagement_id == record.id))).scalars().one()

    guardian = SessionGuardian(db_session, record.id, Authenticator())
    await authed.page.evaluate("fetch('/api/expire', {method:'POST'})")
    await driver.navigate(authed, app_server.base_url + "/")  # lands on /login
    verdict = await guardian.handle(
        authed, role_id=role_row.id, role_config=dict(ROLE_CONFIG, login_url=app_server.login_url)
    )
    assert verdict is SessionVerdict.OK
    events = (await db_session.execute(
        select(SessionEvent).where(SessionEvent.engagement_id == record.id)
    )).scalars().all()
    event_types = [e.event_type for e in events]
    assert "expired" in event_types and "reauth" in event_types
