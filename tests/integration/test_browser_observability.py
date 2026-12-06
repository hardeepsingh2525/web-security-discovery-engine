"""Browser observability: popups, dialogs, frames, downloads, navigation, recovery."""

from __future__ import annotations

import pytest

from tests.conftest import PLAYWRIGHT_AVAILABLE
from wde.browser.driver import ChromiumDriver
from wde.browser.rate_limit import RateLimiter
from wde.errors import BrowserError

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
async def driver(tmp_path):
    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
    await driver.start({"headless": True, "download_dir": str(tmp_path / "downloads"), "dialog_policy": "accept"})
    yield driver
    await driver.shutdown()


@pytest.fixture
async def authed_handle(driver, app_server, monkeypatch):
    from wde.authentication.authenticator import Authenticator

    monkeypatch.setenv("WDE_FIXTURE_USER_USERNAME", "testuser")
    monkeypatch.setenv("WDE_FIXTURE_USER_PASSWORD", "testpass")
    handle = await driver.context_for(role="user")
    driver.enable_observability(handle, dialog_policy="accept")
    config = dict(ROLE_CONFIG, login_url=app_server.login_url)
    result = await Authenticator().login(handle, "user", config)
    assert result.success, result.error
    return handle


async def test_navigation_and_frames_tracked(driver, authed_handle, app_server) -> None:
    await driver.navigate(authed_handle, app_server.base_url + "/")
    page = authed_handle.page
    await page.wait_for_selector("#app-frame")
    observer = authed_handle.observer
    assert any(n["url"].endswith("/") for n in observer.navigations)
    assert any("/frame" in f for f in observer.frames)


async def test_popup_tracked(driver, authed_handle, app_server) -> None:
    await driver.navigate(authed_handle, app_server.base_url + "/")
    await authed_handle.page.click("[data-nav='popup']")
    await authed_handle.page.wait_for_timeout(700)
    popups = authed_handle.observer.popups
    assert len(popups) == 1
    assert "/frame" in popups[0].page.url


async def test_dialog_recorded_and_answered(driver, authed_handle, app_server) -> None:
    await driver.navigate(authed_handle, app_server.base_url + "/")
    await authed_handle.page.click("#btn-dialog")
    await authed_handle.page.wait_for_timeout(400)
    dialogs = authed_handle.observer.dialogs
    assert len(dialogs) == 1
    assert "Proceed with operation?" in dialogs[0]["message"]
    assert dialogs[0]["action"] == "accept"  # page kept flowing


async def test_download_tracked_and_saved(driver, authed_handle, app_server, tmp_path) -> None:
    await driver.navigate(authed_handle, app_server.base_url + "/")
    await authed_handle.page.click("[data-nav='download']")
    await authed_handle.page.wait_for_timeout(700)
    downloads = authed_handle.observer.downloads
    assert len(downloads) == 1
    assert downloads[0]["suggested_filename"] == "report.csv"
    assert downloads[0]["saved_to"] is not None


async def test_browser_recovery_recreates_context_with_session(driver, authed_handle, app_server) -> None:
    """Kill the context out from under the handle; navigation must recover."""
    await driver.navigate(authed_handle, app_server.base_url + "/")
    await authed_handle.context.close()  # simulate crash/closed context
    await driver.navigate(authed_handle, app_server.base_url + "/")  # triggers recover + retry
    assert driver.is_running
    title = await authed_handle.page.title()
    assert title  # navigation completed after recovery


async def test_recover_preserves_sessions_for_roles(driver, authed_handle, app_server) -> None:
    await driver.navigate(authed_handle, app_server.base_url + "/")
    await driver.recover()
    assert driver.is_running
    assert any(h.role == "user" for h in driver._contexts)


async def test_navigate_failure_surfaces_when_not_recoverable(driver, app_server) -> None:
    handle = await driver.context_for(role=None)
    with pytest.raises(BrowserError, match="Navigation failed"):
        await driver.navigate(handle, "http://127.0.0.1:9/nope")  # closed port, not a crash
