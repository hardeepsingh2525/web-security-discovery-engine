"""KI-011 verification: browser traffic traverses the configured upstream proxy.

``browser.proxy`` is wired into the Chromium launch config (driver.py) with
unit coverage of the config parsing only. This acceptance test proves the
end-to-end property: with a proxy configured, the page content actually arrives
through the proxy (the relayed-request log contains the navigation and its
sub-requests) and the recorder still classifies the proxied first-party
exchange normally — capture is host-based, not connection-based.
"""

from __future__ import annotations

import pytest

from tests.conftest import PLAYWRIGHT_AVAILABLE
from wde.browser.driver import ChromiumDriver
from wde.browser.rate_limit import RateLimiter
from wde.network.recorder import NetworkRecorder

pytestmark = pytest.mark.skipif(not PLAYWRIGHT_AVAILABLE,
                                reason="Playwright browsers not installed")


@pytest.fixture
async def proxy_server():
    from tests.fixtures.proxy import RecordingForwardProxy

    proxy = RecordingForwardProxy()
    await proxy.start()
    yield proxy
    await proxy.stop()


async def test_browser_traffic_traverses_configured_proxy(app_server, proxy_server,
                                                          monkeypatch) -> None:
    monkeypatch.setenv("WDE_FIXTURE_USER_USERNAME", "testuser")
    monkeypatch.setenv("WDE_FIXTURE_USER_PASSWORD", "testpass")
    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
    # "<-loopback>" un-bypasses Chromium's implicit localhost exemption so the
    # loopback fixture app is forced through the proxy like a real target
    await driver.start({"headless": True,
                        "proxy": {"server": proxy_server.server_url,
                                  "bypass": "<-loopback>"}})
    try:
        handle = await driver.context_for(role=None)
        recorder = NetworkRecorder(target_host=f"127.0.0.1:{app_server.port}")
        recorder.attach(handle.context)
        segment = recorder.begin_segment()

        # log in through the proxy: GET + POST + authenticated navigation all relay
        await driver.navigate(handle, app_server.login_url)
        await handle.page.fill("input[name='username']", "testuser")
        await handle.page.fill("input[name='password']", "testpass")
        await handle.page.click("button[type='submit']")
        await handle.page.wait_for_load_state("load")
        recorder.end_segment()

        # the authenticated page rendered — content came back through the proxy
        assert "Resource Workspace" in await handle.page.title()

        relayed = proxy_server.relayed
        assert any(f"GET http://127.0.0.1:{app_server.port}/login" in r for r in relayed), \
            f"navigation did not traverse the proxy: {relayed[:5]}"
        assert any(f"POST http://127.0.0.1:{app_server.port}/login" in r for r in relayed), \
            f"login POST did not traverse the proxy: {relayed[:5]}"
        # sub-resources traverse too (asset requests from the page, not just the navigation)
        assert any(r.startswith("GET http://127.0.0.1:") and not r.endswith("/login")
                   for r in relayed), f"only the navigation traversed: {relayed[:5]}"

        # the proxied exchange is captured and classified normally
        exchanges = recorder.segment_exchanges(segment)
        assert any(e.classification == "first_party" and e.path == "/login"
                   and e.method == "POST" for e in exchanges), \
            "proxied login POST not captured by the recorder"
    finally:
        await driver.shutdown()
