"""Independent Discovery Auditor (plan.md Module H, §16 Phase 6).

Controlled deliberately-omitted methodology: the expected ledger is built from
a real discovery pass, then specific elements are *removed from the ledger*
(simulating a discovery-agent omission). The auditor's independent passes must
detect them (AC1), propose tasks (AC3), and a fully-explored stable page must
produce no findings (no false positives).
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from tests.conftest import PLAYWRIGHT_AVAILABLE
from wde.auditor.auditor import DiscoveryAuditor
from wde.authentication.authenticator import Authenticator
from wde.browser.driver import ChromiumDriver
from wde.browser.rate_limit import RateLimiter
from wde.coverage.engine import CoverageEngine
from wde.discovery.engine import DiscoveryEngine
from wde.hierarchy.builder import HierarchyBuilder
from wde.network.recorder import NetworkRecorder
from wde.state.models import AuditResult, ExplorationTask, InteractiveElement, Role
from wde.state.repository import TaskRepository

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

FAST_AUDIT = {"settle_ms": 150}


@pytest.fixture
async def env(db_session, session_factory, make_engagement, app_server, monkeypatch):
    monkeypatch.setenv("WDE_FIXTURE_USER_USERNAME", "testuser")
    monkeypatch.setenv("WDE_FIXTURE_USER_PASSWORD", "testpass")
    record = await make_engagement(target_url=app_server.base_url)
    await db_session.commit()

    role_row = (await db_session.execute(
        select(Role).where(Role.engagement_id == record.id)
    )).scalars().one()

    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
    await driver.start({"headless": True})
    handle = await driver.context_for(role="user")
    auth = await Authenticator().login(handle, "user", dict(ROLE_CONFIG, login_url=app_server.login_url))
    assert auth.success
    await driver.navigate(handle, app_server.base_url + "/")
    await handle.page.wait_for_selector("#forms-section")

    discovery = DiscoveryEngine(enable_visual=False, enable_a11y=False)
    recorder = NetworkRecorder(target_host=f"127.0.0.1:{app_server.port}")
    recorder.attach(handle.context)
    hierarchy = HierarchyBuilder(db_session, record.id, record.target_url)
    tasks_repo = TaskRepository(db_session)

    auditor = DiscoveryAuditor(
        db_session, engagement_id=record.id,
        discovery_factory=lambda: DiscoveryEngine(enable_visual=False, enable_a11y=False),
        tasks=tasks_repo, **FAST_AUDIT,
    )

    class Env:
        pass

    env = Env()
    env.driver, env.handle, env.page = driver, handle, handle.page
    env.discovery, env.auditor, env.tasks_repo = discovery, auditor, tasks_repo
    env.hierarchy, env.session = hierarchy, db_session
    env.role_id, env.record_id = role_row.id, record.id
    yield env
    await driver.shutdown()


async def _recorded_ledger(env, page_id) -> dict[str, dict]:
    rows = (await env.session.execute(
        select(InteractiveElement).where(InteractiveElement.page_id == page_id)
    )).scalars().all()
    return {r.identity_hash: (r.selector_candidates or {}).get("observation", {}) for r in rows}


async def _discover_and_record(env, page_id) -> dict[str, dict]:
    discovery_scan = await env.discovery.scan(env.page, dom_only=True)
    await env.hierarchy.record_page(
        route=discovery_scan.route, title=discovery_scan.page_title,
        state_fingerprint=discovery_scan.state_fingerprint,
    )
    from wde.discovery.registry import ElementRegistry

    registry = ElementRegistry(env.session)
    await registry.persist(
        page_id=page_id, role_id=env.role_id, elements=discovery_scan.elements)
    await env.session.commit()
    return await _recorded_ledger(env, page_id)


async def test_ac1_deliberately_omitted_elements_detected(env) -> None:
    """Controlled omission: two real elements are removed from the recorded
    ledger (discovery-agent omission); the auditor's independent passes must
    detect them and propose tasks (AC1 + AC3)."""
    page_id = await env.hierarchy.record_page(
        route="/", title="Resource Workspace", state_fingerprint="audit-fp")
    ledger = await _discover_and_record(env, page_id)
    assert len(ledger) >= 5

    # deliberately omit two elements from the ledger
    omitted = sorted(ledger.keys())[:2]
    tampered = {k: v for k, v in ledger.items() if k not in omitted}

    report = await env.auditor.audit_page(env.handle, page_id=page_id, expected=tampered)
    assert report.passes, "audit passes did not run"

    detected_hashes = {f.discrepancy.get("identity_hash") for f in report.findings
                       if f.audit_type == "missing_element"}
    assert set(omitted) <= detected_hashes, (
        f"auditor missed deliberately omitted elements; detected: {detected_hashes}")

    # AC3: findings for missed elements created proposed DISCOVERED tasks
    assert len(report.tasks_created) >= 2
    rows = (await env.session.execute(
        select(ExplorationTask).where(ExplorationTask.engagement_id == env.record_id)
    )).scalars().all()
    proposed = [t for t in rows if ":audit:" in (t.dedup_key or "")]
    assert proposed, "no auditor-proposed tasks persisted"
    assert all(t.execution_status == "DISCOVERED" for t in proposed)  # proposes, never queues (TD-011)

    # audit_results persisted with the proposal linkage
    audits = (await env.session.execute(
        select(AuditResult).where(AuditResult.page_id == page_id)
    )).scalars().all()
    assert any(a.resolution_status == "pending_proposal" for a in audits)


async def test_stable_surface_no_false_positives(env) -> None:
    """A fully-recorded, stable surface must produce NO missing-element findings
    (auditor precision matters as much as recall)."""
    page_id = await env.hierarchy.record_page(
        route="/", title="Resource Workspace", state_fingerprint="stable-fp")
    await _discover_and_record(env, page_id)
    ledger = await _recorded_ledger(env, page_id)

    report = await env.auditor.audit_page(env.handle, page_id=page_id, expected=ledger)
    missing = [f for f in report.findings if f.audit_type == "missing_element"]
    assert missing == [], f"false-positive findings on a stable surface: {missing}"


async def test_proposals_flow_through_coverage_queue(env) -> None:
    """Re-exploration workflow (H3): auditor proposes DISCOVERED; coverage
    engine queues them (TD-011: the coverage engine disposes)."""
    page_id = await env.hierarchy.record_page(
        route="/", title="Resource Workspace", state_fingerprint="proposal-fp")
    ledger = await _discover_and_record(env, page_id)
    omitted = sorted(ledger.keys())[:1]
    tampered = {k: v for k, v in ledger.items() if k not in omitted}

    await env.auditor.audit_page(env.handle, page_id=page_id, expected=tampered)

    coverage = CoverageEngine(env.session, env.record_id)
    queued = await coverage.queue_auditor_proposals()
    await env.session.commit()
    assert queued, "coverage engine did not queue auditor proposals"

    rows = (await env.session.execute(
        select(ExplorationTask).where(ExplorationTask.engagement_id == env.record_id)
    )).scalars().all()
    audit_tasks = [t for t in rows if ":audit:" in (t.dedup_key or "")]
    assert all(t.execution_status == "QUEUED" for t in audit_tasks)


async def test_ac2_unresolved_findings_block_certification(env) -> None:
    """AC2: open auditor findings prevent page certification; resolved ones do not."""
    coverage = CoverageEngine(env.session, env.record_id)
    page_id = await env.hierarchy.record_page(
        route="/", title="Resource Workspace", state_fingerprint="cert-fp")
    ledger = await _discover_and_record(env, page_id)
    omitted = sorted(ledger.keys())[:1]
    tampered = {k: v for k, v in ledger.items() if k not in omitted}

    await env.auditor.audit_page(env.handle, page_id=page_id, expected=tampered)

    verdict = await coverage.reconcile_page(page_id)
    assert verdict["open_audit_findings"] > 0
    assert verdict["certifiable"] is False  # AC2

    # resolution: proposals queued (and executed elsewhere) + findings marked
    await coverage.queue_auditor_proposals()
    audits = (await env.session.execute(
        select(AuditResult).where(AuditResult.page_id == page_id)
    )).scalars().all()
    for audit in audits:
        if audit.resolution_status == "pending_proposal":
            audit.resolution_status = "task_created"
    await env.session.commit()

    verdict = await coverage.reconcile_page(page_id)
    assert verdict["certifiable"] is True


async def test_visual_pass_detects_omission_with_mock_vision(env) -> None:
    """The optional visual pass (secondary per KI-005): a mock vision model
    returns a box over an omitted element; the auditor detects it."""
    page_id = await env.hierarchy.record_page(
        route="/", title="Resource Workspace", state_fingerprint="visual-fp")
    ledger = await _discover_and_record(env, page_id)


    obs_scan = await env.discovery.scan(env.page, dom_only=True)
    omitted_hash = next(
        (e.identity_hash for e in obs_scan.elements
         if e.observation.get("text") == "Open Workflow"),
        None,
    )
    assert omitted_hash is not None and omitted_hash in ledger
    # omit the Open Workflow element from the ledger
    tampered = {k: v for k, v in ledger.items() if k != omitted_hash}

    async def mock_vision(screenshot: bytes) -> list[dict]:
        real_box = await env.page.locator("#btn-open-workflow").bounding_box()
        return [{"x": real_box["x"], "y": real_box["y"], "w": real_box["width"],
                 "h": real_box["height"], "label": "button"}]

    auditor = DiscoveryAuditor(
        env.session, engagement_id=env.record_id,
        discovery_factory=lambda: DiscoveryEngine(enable_visual=False, enable_a11y=False),
        tasks=env.tasks_repo, vision=mock_vision, **FAST_AUDIT,
    )
    # the visual pass resolves boxes through the shared extractor → identity match
    report = await auditor.audit_page(env.handle, page_id=page_id, expected=tampered)
    detected = {f.discrepancy.get("identity_hash") for f in report.findings
                if f.audit_type == "missing_element"}
    assert omitted_hash in detected


async def test_keyboard_pass_detects_palette_control(env, app_server) -> None:
    """Keyboard traversal pass (KI-023 refinement): a command palette that is
    hidden until Ctrl/Cmd+K is invisible to ordinary discovery scans — the
    keyboard pass must detect it as a missing element and propose a task."""
    await env.page.goto(app_server.base_url + "/palette")
    await env.page.wait_for_load_state("domcontentloaded")
    page_id = await env.hierarchy.record_page(
        route="/palette", title="Palette Page", state_fingerprint="palette-fp")
    ledger = await _discover_and_record(env, page_id)
    assert ledger, "nothing discovered on /palette"

    report = await env.auditor.audit_page(env.handle, page_id=page_id, expected=ledger)
    assert report.passes.get("keyboard_traversal") is not None
    assert report.passes["keyboard_traversal"]["palette"] is True, \
        "palette probe did not detect the fixture palette"

    kb_findings = [f for f in report.findings
                   if "keyboard_traversal" in f.detected_by
                   and f.audit_type == "missing_element"]
    assert kb_findings, "keyboard pass detected no palette control"
    assert any("palette" in (f.observation or {}).get("ariaLabel", "").lower()
               or "palette" in (f.observation or {}).get("text", "").lower()
               for f in kb_findings), \
        f"palette control not among keyboard findings: {[f.observation for f in kb_findings]}"
    # the finding proposes a task like every other missing_element (H3)
    assert report.tasks_created, "keyboard finding produced no proposed task"


async def test_keyboard_pass_no_false_positives_on_known_surface(env) -> None:
    """The keyboard pass adds no findings when every focused control is already
    in the ledger (precision matters as much as recall)."""
    page_id = await env.hierarchy.record_page(
        route="/", title="Resource Workspace", state_fingerprint="kb-stable-fp")
    ledger = await _discover_and_record(env, page_id)

    report = await env.auditor.audit_page(env.handle, page_id=page_id, expected=ledger)
    kb_findings = [f for f in report.findings
                   if "keyboard_traversal" in f.detected_by
                   and f.audit_type == "missing_element"]
    assert kb_findings == [], \
        f"keyboard pass false positives on a fully-recorded surface: {[f.observation for f in kb_findings]}"
