"""Live network capture against the application fixture (plan.md §6.1–6.2)."""

from __future__ import annotations

import json

import pytest

from tests.conftest import PLAYWRIGHT_AVAILABLE
from wde.authentication.authenticator import Authenticator
from wde.browser.driver import ChromiumDriver
from wde.browser.rate_limit import RateLimiter
from wde.evidence.store import EvidenceStore
from wde.network.filters import CLASSIFICATION_FIRST_PARTY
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


async def _run_flow(app_server, monkeypatch, tmp_path):
    monkeypatch.setenv("WDE_FIXTURE_USER_USERNAME", "testuser")
    monkeypatch.setenv("WDE_FIXTURE_USER_PASSWORD", "testpass")

    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
    await driver.start({"headless": True})
    recorder = NetworkRecorder(
        target_host=f"127.0.0.1:{app_server.port}",
        max_body_bytes=1_000_000,
    )
    try:
        handle = await driver.context_for(role="user")
        recorder.attach(handle.context)

        # 1. login (document POST with urlencoded credentials)
        auth = await Authenticator().login(handle, "user", dict(ROLE_CONFIG, login_url=app_server.login_url))
        assert auth.success

        # 2. exercise the API surface
        page = handle.page
        await page.click("#btn-create")
        await page.wait_for_function("document.getElementById('result').textContent.startsWith('create:201')")
        await page.click("#btn-submit-form")
        await page.wait_for_function("document.getElementById('result').textContent.startsWith('submit:201')")
        await page.click("#btn-search")
        await page.wait_for_function("document.getElementById('result').textContent.startsWith('search:200')")
        await page.wait_for_timeout(1900)  # > poll interval (1.5s): background noise lands

        return driver, handle, recorder
    finally:
        pass  # callers shut the driver down so recorder tasks can finish


async def test_all_traffic_captured_with_status_and_method(app_server, monkeypatch, tmp_path) -> None:
    driver, handle, recorder = await _run_flow(app_server, monkeypatch, tmp_path)
    try:
        by_path = {}
        for e in recorder.exchanges:
            by_path.setdefault(e.path, []).append(e)

        assert "/login" in by_path
        assert "/api/resources" in by_path
        assert "/api/submit" in by_path
        assert "/api/search" in by_path
        assert "/api/poll" in by_path  # background noise captured too

        login = by_path["/login"][-1]
        assert login.method == "POST" and login.is_navigation

        search = by_path["/api/search"][-1]
        assert search.method == "GET"
        assert "q=alpha" in search.query and "page=2" in search.query
        assert search.response_status == 200

        poll = by_path["/api/poll"][-1]
        assert poll.response_status == 200
    finally:
        await driver.shutdown()


async def test_json_and_form_bodies_preserved(app_server, monkeypatch, tmp_path) -> None:
    driver, handle, recorder = await _run_flow(app_server, monkeypatch, tmp_path)
    try:
        by_path = {}
        for e in recorder.exchanges:
            by_path.setdefault((e.method, e.path), []).append(e)

        create = by_path[("POST", "/api/resources")][-1]
        assert create.request_body == {"name": "Test Resource", "type": "employee"}
        assert create.content_type == "application/json"
        assert create.response_status == 201

        submit = by_path[("POST", "/api/submit")][-1]
        assert submit.request_body == {"field_one": "alpha", "field_two": "beta"}
        assert submit.response_status == 201
    finally:
        await driver.shutdown()


async def test_credentials_redacted_in_records(app_server, monkeypatch, tmp_path) -> None:
    driver, handle, recorder = await _run_flow(app_server, monkeypatch, tmp_path)
    try:
        jsonl = recorder.to_jsonl()
        assert "testpass" not in jsonl          # password value never present
        assert "testuser" in jsonl              # non-sensitive values stay
        assert "***REDACTED***" in jsonl        # sensitive values masked

        login_records = [e for e in recorder.exchanges if e.path == "/login" and e.method == "POST"]
        assert login_records
        assert login_records[-1].request_body["password"] == "***REDACTED***"
    finally:
        await driver.shutdown()


async def test_classification_first_party_and_bodies_to_evidence(
    app_server, monkeypatch, tmp_path, db_session, session_factory
) -> None:
    import uuid
    from pathlib import Path

    from wde.engagement.config import load_spec_file
    from wde.engagement.manager import EngagementManager

    spec_file = Path(__file__).resolve().parents[1] / "fixtures" / "configs" / "engagement_valid.yaml"
    spec = load_spec_file(str(spec_file))
    spec.engagement.name = f"netcap-{uuid.uuid4().hex[:10]}"
    record = await EngagementManager(db_session).create_from_spec(spec)
    await db_session.commit()

    monkeypatch.setenv("WDE_FIXTURE_USER_USERNAME", "testuser")
    monkeypatch.setenv("WDE_FIXTURE_USER_PASSWORD", "testpass")
    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
    await driver.start({"headless": True})
    store = EvidenceStore(tmp_path / "evidence", session_factory, record.id)
    recorder = NetworkRecorder(target_host=f"127.0.0.1:{app_server.port}", evidence_store=store)
    try:
        handle = await driver.context_for(role="user")
        recorder.attach(handle.context)
        auth = await Authenticator().login(handle, "user", dict(ROLE_CONFIG, login_url=app_server.login_url))
        assert auth.success
        await handle.page.click("#btn-create")
        await handle.page.wait_for_function(
            "document.getElementById('result').textContent.startsWith('create:201')"
        )
        await handle.page.wait_for_timeout(1500)  # response-body capture tasks settle

        api = [e for e in recorder.exchanges if e.path == "/api/resources"]
        assert api
        assert api[-1].classification == CLASSIFICATION_FIRST_PARTY
        assert api[-1].response_body_ref is not None

        payload = json.loads(await store.get_by_ref(api[-1].response_body_ref))
        assert payload["created"]["name"] == "Test Resource"

        request_ref = api[-1].request_body_ref
        assert request_ref is not None
        assert json.loads(await store.get_by_ref(request_ref))["name"] == "Test Resource"

        report = await store.verify()
        assert report["integrity"] == "pass"
    finally:
        await driver.shutdown()


async def test_recording_segments_stamp_exchanges(app_server, monkeypatch, tmp_path) -> None:
    driver, handle, recorder = await _run_flow(app_server, monkeypatch, tmp_path)
    try:
        segment = recorder.begin_segment()
        await handle.page.click("#btn-create")
        await handle.page.wait_for_function(
            "document.getElementById('result').textContent.startsWith('create:201')"
        )
        ended = recorder.end_segment()
        assert ended == segment
        in_segment = recorder.segment_exchanges(segment)
        assert any(e.path == "/api/resources" and e.method == "POST" for e in in_segment)
        assert all(e.recording_id == segment for e in in_segment)
        assert recorder._segment is None
    finally:
        await driver.shutdown()
