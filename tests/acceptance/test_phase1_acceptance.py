"""Phase 1 acceptance criteria (plan.md §16 Phase 1).

1. Browser can authenticate to a test application.
2. Requests and responses are captured.
3. JSON and form request bodies are preserved.
4. Sensitive data is redacted in ordinary logs.
5. Browser state can be restored.
Plus roadmap items verified here: HAR export, popups/frames/dialogs/downloads
tracking, configurable rate limiting, navigation recovery.
"""

from __future__ import annotations

import json

import pytest

from tests.conftest import PLAYWRIGHT_AVAILABLE
from wde.authentication.authenticator import Authenticator
from wde.browser.driver import ChromiumDriver
from wde.browser.rate_limit import RateLimiter
from wde.network.recorder import NetworkRecorder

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
    await driver.start({"headless": True, "download_dir": str(tmp_path / "downloads")})
    yield driver
    await driver.shutdown()


@pytest.fixture
async def session(app_server, monkeypatch):
    monkeypatch.setenv("WDE_FIXTURE_USER_USERNAME", "testuser")
    monkeypatch.setenv("WDE_FIXTURE_USER_PASSWORD", "testpass")


# --- 1. Browser can authenticate to a test application ----------------------


async def test_ac1_browser_authenticates(driver, app_server, session) -> None:
    handle = await driver.context_for(role="user")
    result = await Authenticator().login(handle, "user", dict(ROLE_CONFIG, login_url=app_server.login_url))
    assert result.success, result.error
    await driver.navigate(handle, app_server.base_url + "/")
    assert "Resource Workspace" in await handle.page.title()


# --- 2, 3, 4. Capture, bodies, redaction -------------------------------------


async def test_ac2_ac3_ac4_capture_bodies_redaction(driver, app_server, session) -> None:
    handle = await driver.context_for(role="user")
    recorder = NetworkRecorder(target_host=f"127.0.0.1:{app_server.port}")
    recorder.attach(handle.context)

    auth = await Authenticator().login(handle, "user", dict(ROLE_CONFIG, login_url=app_server.login_url))
    assert auth.success

    page = handle.page
    await page.click("#btn-create")
    await page.wait_for_function("document.getElementById('result').textContent.startsWith('create:201')")
    await page.click("#btn-submit-form")
    await page.wait_for_function("document.getElementById('result').textContent.startsWith('submit:201')")
    await page.wait_for_timeout(1900)  # past the 1.5s background-poll interval

    # AC2: requests and responses captured
    by_path = {}
    for e in recorder.exchanges:
        by_path.setdefault((e.method, e.path), []).append(e)
    assert ("POST", "/api/resources") in by_path
    assert ("GET", "/api/poll") in by_path

    # AC3: JSON and form request bodies preserved
    create = by_path[("POST", "/api/resources")][-1]
    assert create.request_body == {"name": "Test Resource", "type": "employee"}
    assert create.response_status == 201
    submit = by_path[("POST", "/api/submit")][-1]
    assert submit.request_body == {"field_one": "alpha", "field_two": "beta"}

    # AC4: sensitive data redacted in ordinary logs
    jsonl = recorder.to_jsonl()
    assert "testpass" not in jsonl
    assert by_path[("POST", "/login")][-1].request_body["password"] == "***REDACTED***"


# --- 5. Browser state can be restored ----------------------------------------


async def test_ac5_browser_state_restored(driver, app_server, session) -> None:
    first = await driver.context_for(role="user")
    auth = await Authenticator().login(first, "user", dict(ROLE_CONFIG, login_url=app_server.login_url))
    assert auth.success
    state = await driver.save_session(first)

    second = await driver.context_for(role="user", storage_state=state)
    await driver.navigate(second, app_server.base_url + "/")
    await second.page.wait_for_selector("h1")
    assert "Resource Workspace" in await second.page.title()  # no login redirect


# --- roadmap items: HAR export, tracking, recovery, throttling ---------------


async def test_har_export_written_on_context_close(driver, app_server, session, tmp_path) -> None:
    har_path = tmp_path / "evidence" / "run.har"
    handle = await driver.context_for(role="user", har_path=har_path)
    auth = await Authenticator().login(handle, "user", dict(ROLE_CONFIG, login_url=app_server.login_url))
    assert auth.success
    await handle.page.click("#btn-search")
    await handle.page.wait_for_timeout(300)
    await handle.context.close()

    assert har_path.exists()
    har = json.loads(har_path.read_text())
    entries = har["log"]["entries"]
    assert any("/api/search" in e["request"]["url"] for e in entries)
    assert any(e["request"]["method"] == "POST" and "/login" in e["request"]["url"] for e in entries)


async def test_popup_frame_dialog_download_tracked(driver, app_server, session, tmp_path) -> None:
    handle = await driver.context_for(role="user")
    driver.enable_observability(handle, dialog_policy="accept")
    auth = await Authenticator().login(handle, "user", dict(ROLE_CONFIG, login_url=app_server.login_url))
    assert auth.success
    page = handle.page

    await page.click("#btn-dialog")
    await page.click("[data-nav='popup']")
    await page.click("[data-nav='download']")
    await page.wait_for_timeout(800)

    observer = handle.observer
    assert observer.dialogs and "Proceed with operation?" in observer.dialogs[0]["message"]
    assert len(observer.popups) == 1 and "/frame" in observer.popups[0].page.url
    assert any("/frame" in f for f in observer.frames)
    assert observer.downloads and observer.downloads[0]["saved_to"] is not None


async def test_navigation_recovery(driver, app_server, session) -> None:
    handle = await driver.context_for(role="user")
    await driver.navigate(handle, app_server.base_url + "/")
    await handle.context.close()  # crash simulation
    await driver.navigate(handle, app_server.base_url + "/")  # recovers and retries
    assert driver.is_running


async def test_rate_limiting_paces_actions(driver, app_server, session) -> None:
    import time

    throttled = ChromiumDriver(
        rate_limiter=RateLimiter(enabled=True, max_requests_per_second=1000, action_delay_ms=80)
    )
    await throttled.start({"headless": True})
    try:
        handle = await throttled.context_for(role=None)
        await throttled.navigate(handle, app_server.base_url + "/login")
        start = time.monotonic()
        await throttled.navigate(handle, app_server.login_url)
        assert time.monotonic() - start >= 0.07  # action delay enforced
    finally:
        await throttled.shutdown()
