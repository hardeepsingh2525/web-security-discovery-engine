"""Authenticator against the live fixture application (D-011, TD-008, D-028)."""

from __future__ import annotations

import pytest

from tests.conftest import PLAYWRIGHT_AVAILABLE
from wde.authentication.authenticator import Authenticator
from wde.browser.driver import ChromiumDriver
from wde.browser.rate_limit import RateLimiter
from wde.errors import ConfigError

pytestmark = pytest.mark.skipif(not PLAYWRIGHT_AVAILABLE, reason="Playwright browsers not installed")

SELECTORS = {
    "username": "input[name='username']",
    "password": "input[name='password']",
    "submit": "button[type='submit']",
}


def role_config(app_server) -> dict:
    return {
        "credentials_ref": "WDE_FIXTURE_USER",
        "login_url": app_server.login_url,
        "selectors": SELECTORS,
        "success_indicator": "text=Resource Workspace",
    }


@pytest.fixture
async def driver():
    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
    await driver.start({"headless": True})
    yield driver
    await driver.shutdown()


async def test_login_success_reaches_workspace(driver, app_server, monkeypatch) -> None:
    monkeypatch.setenv("WDE_FIXTURE_USER_USERNAME", "testuser")
    monkeypatch.setenv("WDE_FIXTURE_USER_PASSWORD", "testpass")
    handle = await driver.context_for(role="user")
    result = await Authenticator().login(handle, "user", role_config(app_server))
    assert result.success, result.error
    assert app_server.base_url in result.final_url
    assert "Sign in" not in await handle.page.title()


async def test_login_failure_is_visible(driver, app_server, monkeypatch) -> None:
    monkeypatch.setenv("WDE_FIXTURE_USER_USERNAME", "testuser")
    monkeypatch.setenv("WDE_FIXTURE_USER_PASSWORD", "wrong-password")
    handle = await driver.context_for(role="user")
    result = await Authenticator().login(handle, "user", role_config(app_server))
    assert not result.success
    assert "success indicator" in (result.error or "")


async def test_missing_selectors_refused(driver, app_server, monkeypatch) -> None:
    monkeypatch.setenv("WDE_FIXTURE_USER_USERNAME", "testuser")
    monkeypatch.setenv("WDE_FIXTURE_USER_PASSWORD", "testpass")
    handle = await driver.context_for(role=None)
    config = role_config(app_server)
    config["selectors"] = {"username": "input[name='username']"}
    with pytest.raises(ConfigError, match="selectors missing"):
        await Authenticator().login(handle, "user", config)


async def test_missing_credentials_refused(driver, app_server, monkeypatch) -> None:
    monkeypatch.delenv("WDE_FIXTURE_USER_USERNAME", raising=False)
    monkeypatch.delenv("WDE_FIXTURE_USER_PASSWORD", raising=False)
    handle = await driver.context_for(role=None)
    with pytest.raises(ConfigError, match="WDE_FIXTURE_USER_USERNAME"):
        await Authenticator().login(handle, "user", role_config(app_server))


async def test_session_restore_via_storage_state(driver, app_server, monkeypatch) -> None:
    """Acceptance: browser state can be restored (login once, reuse in a fresh context)."""
    monkeypatch.setenv("WDE_FIXTURE_USER_USERNAME", "testuser")
    monkeypatch.setenv("WDE_FIXTURE_USER_PASSWORD", "testpass")
    first = await driver.context_for(role="user")
    result = await Authenticator().login(first, "user", role_config(app_server))
    assert result.success

    state = await driver.save_session(first)
    second = await driver.context_for(role="user", storage_state=state)
    await driver.navigate(second, app_server.base_url + "/")
    await second.page.wait_for_selector("h1")
    assert "Resource Workspace" in await second.page.title()
