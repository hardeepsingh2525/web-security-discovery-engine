"""Phase 6 acceptance criteria (plan.md §16 Phase 6).

1. Deliberately omitted elements are detected by at least one independent
   verification method in controlled test scenarios.
2. Unresolved discrepancies prevent certification.
3. Auditor findings create new exploration tasks.

Plus the orchestrator integration: the end-to-end run executes audit rounds
after the queue drains, with no false-positive findings on the stable surface.
"""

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
from wde.exploration.executor import ElementExecutor
from wde.exploration.planner import DeterministicPlanner
from wde.exploration.policy import PolicyGate
from wde.exploration.workflow_stack import WorkflowStack
from wde.forms.explorer import FormExplorer
from wde.hierarchy.builder import HierarchyBuilder
from wde.network.recorder import NetworkRecorder
from wde.state.models import AuditResult, ExplorationTask, InteractiveElement, Role
from wde.state.path_replay import PathReplay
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
    registry = ElementRegistry(db_session)
    tasks_repo = TaskRepository(db_session)
    planner = DeterministicPlanner()
    policy = PolicyGate(execution_profile="lower-env", external_side_effects="deny",
                        allowed_operations=[], denied_url_patterns=[],
                        scope_include=[], scope_exclude=[])
    workflows = WorkflowStack(db_session, record.id, role_row.id)
    replay = PathReplay(db_session, record.id, role_row.id)
    executor = ElementExecutor(policy=policy, recorder=recorder, discovery=discovery,
                               path_replay=replay, workflow_stack=workflows, guardian=None)
    executor.set_test_data_prefix("wt-")
    explorer = FormExplorer(db_session, policy=policy, recorder=recorder, workflows=workflows,
                            test_data_prefix="wt-")

    class Env:
        pass

    env = Env()
    env.driver, env.handle, env.page = driver, handle, handle.page
    env.discovery, env.hierarchy, env.registry = discovery, hierarchy, registry
    env.tasks_repo, env.planner, env.policy = tasks_repo, planner, policy
    env.executor, env.explorer = executor, explorer
    env.role_id, env.record_id = role_row.id, record.id
    env.session = db_session

    async def _enqueue(tasks_repo, planner, elements, element_rows, role_id):
        count = 0
        for element in elements:
            if element.collision or element.uncertain:
                continue
            row_id = element_rows.get(element.identity_hash)
            if row_id is None:
                continue
            observation = element.observation
            if observation.get("tag") == "input" and observation.get("type") == "file":
                continue
            from wde.exploration.planner import assign_op

            op = assign_op(observation)
            plan = planner.plan(observation, op=op)
            label = (observation.get("text", "") + " " + observation.get("ariaLabel", "")).lower()
            if any(pat in label for pat in ("sign out", "signout", "log out", "logout")):
                skip_id = await tasks_repo.create(
                    engagement_id=env.record_id, element_id=row_id, task_type="click",
                    risk_category="2", expected_network_evidence="none",
                    dedup_key=f"click:{element.identity_hash}", role_id=role_id)
                await tasks_repo.ensure_not_applicable(skip_id, "session preservation")
                count += 1
                continue
            task_id = await tasks_repo.create(
                engagement_id=env.record_id, element_id=row_id, task_type=op,
                risk_category=plan.risk_category,
                expected_network_evidence=plan.expected_network_evidence,
                dedup_key=f"{op}:{element.identity_hash}", role_id=role_id)
            await tasks_repo.ensure_queued(task_id)
            count += 1
        return count

    env._enqueue = _enqueue
    yield env
    await driver.shutdown()


async def _ledger_observations(session, page_id) -> dict[str, dict]:
    """The recorded ledger: identity → observation (from element rows)."""
    rows = (await session.execute(
        select(InteractiveElement).where(InteractiveElement.page_id == page_id)
    )).scalars().all()
    return {r.identity_hash: (r.selector_candidates or {}).get("observation", {}) for r in rows}


async def _full_discover_and_record(env, page_id) -> dict[str, dict]:
    """Mirror the orchestrator's discovery pipeline: full multi-source scan,
    persist, form exploration (may reveal conditionals), DOM rescan, persist."""
    scan = await env.discovery.scan(env.page, dom_only=False)
    await env.hierarchy.record_page(
        route=scan.route, title=scan.page_title, state_fingerprint=scan.state_fingerprint)
    await env.registry.persist(page_id=page_id, role_id=env.role_id, elements=scan.elements)
    await env.explorer.explore_forms(
        env.handle, path_id=uuid.uuid4(), fingerprint_of=None,
        role_config=ROLE_CONFIG, role_id=env.role_id)
    rescan = await env.discovery.scan(env.page, dom_only=True)
    await env.registry.persist(page_id=page_id, role_id=env.role_id, elements=rescan.elements)
    await env.session.commit()
    return await _ledger_observations(env.session, page_id)


async def test_ac1_ac3_omitted_elements_detected_and_tasks_created(env) -> None:
    """Controlled deliberately-omitted scenario: the ledger is built from a full
    discovery pass, then specific elements are removed from it (simulating a
    discovery-agent omission). The auditor's independent passes must detect
    them (AC1) and create new exploration tasks (AC3)."""
    from wde.auditor.auditor import DiscoveryAuditor

    page_id = await env.hierarchy.record_page(
        route="/", title="Resource Workspace", state_fingerprint="p6-fp")
    ledger = await _full_discover_and_record(env, page_id)
    assert len(ledger) >= 10

    # deliberate omission: remove two real controls from the ledger
    by_text = {}
    for identity, obs in ((k, v) for k, v in ledger.items()):
        text = str((obs or {}).get("text", ""))
        by_text.setdefault(text, identity)
    omit = [by_text["Search"], by_text["Delete record"]]
    tampered = {k: v for k, v in ledger.items() if k not in omit}

    auditor = DiscoveryAuditor(
        env.session, engagement_id=env.record_id,
        discovery_factory=lambda: DiscoveryEngine(enable_visual=False, enable_a11y=False),
        tasks=env.tasks_repo, settle_ms=150,
    )
    report = await auditor.audit_page(env.handle, page_id=page_id, expected=tampered)

    detected = {f.discrepancy.get("identity_hash") for f in report.findings
                if f.audit_type == "missing_element"}
    assert set(omit) <= detected, (
        f"omitted controls not detected; detected={detected}")

    # AC3: the findings became proposed DISCOVERED exploration tasks
    proposed = (await env.session.execute(
        select(ExplorationTask).where(ExplorationTask.engagement_id == env.record_id)
    )).scalars().all()
    audit_proposals = [t for t in proposed if ":audit:" in (t.dedup_key or "")]
    assert len(audit_proposals) >= 2
    assert all(t.execution_status == "DISCOVERED" for t in audit_proposals)


async def test_ac2_open_findings_block_certification(env) -> None:
    from wde.auditor.auditor import DiscoveryAuditor
    from wde.coverage.engine import CoverageEngine

    page_id = await env.hierarchy.record_page(
        route="/", title="Resource Workspace", state_fingerprint="p6-cert-fp")
    ledger = await _full_discover_and_record(env, page_id)
    omit = sorted(ledger.keys())[:1]
    tampered = {k: v for k, v in ledger.items() if k not in omit}

    auditor = DiscoveryAuditor(
        env.session, engagement_id=env.record_id,
        discovery_factory=lambda: DiscoveryEngine(enable_visual=False, enable_a11y=False),
        tasks=env.tasks_repo, settle_ms=150,
    )
    await auditor.audit_page(env.handle, page_id=page_id, expected=tampered)

    coverage = CoverageEngine(env.session, env.record_id)
    verdict = await coverage.reconcile_page(page_id)
    assert verdict["open_audit_findings"] > 0
    assert verdict["certifiable"] is False

    # resolving the findings (dispositions recorded) unblocks certification
    audits = (await env.session.execute(
        select(AuditResult).where(AuditResult.page_id == page_id)
    )).scalars().all()
    for audit in audits:
        audit.resolution_status = "task_created"
    await env.session.commit()
    verdict = await coverage.reconcile_page(page_id)
    assert verdict["certifiable"] is True


async def test_no_false_positives_on_fully_explored_surface(env) -> None:
    from wde.auditor.auditor import DiscoveryAuditor

    page_id = await env.hierarchy.record_page(
        route="/", title="Resource Workspace", state_fingerprint="p6-stable-fp")
    ledger = await _full_discover_and_record(env, page_id)

    auditor = DiscoveryAuditor(
        env.session, engagement_id=env.record_id,
        discovery_factory=lambda: DiscoveryEngine(enable_visual=False, enable_a11y=False),
        tasks=env.tasks_repo, settle_ms=150,
    )
    report = await auditor.audit_page(env.handle, page_id=page_id, expected=ledger)
    missing = [f for f in report.findings if f.audit_type == "missing_element"]
    assert missing == [], (
        f"false positives on a fully-explored stable surface: "
        f"{[f.discrepancy for f in missing]}")
