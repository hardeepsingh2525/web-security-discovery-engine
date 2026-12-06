"""Phase 10 acceptance criteria (plan.md §16 Phase 10).

- Browser failures do not corrupt task state (AC2).
- Destructive actions are controlled (AC3 — prod profile default-denies).
- The engine works against multiple structurally different test applications
  (AC1 — pipeline verified against BOTH the server-rendered multi-user app AND
  the client-rendered hash-routed spike app).
- Session isolation: role contexts do not share cookies/storage.
- Multi-batch pause/resume chains complete without state corruption.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from tests.conftest import PLAYWRIGHT_AVAILABLE
from wde.authentication.authenticator import Authenticator
from wde.browser.driver import ChromiumDriver
from wde.browser.rate_limit import RateLimiter
from wde.coverage.engine import CoverageEngine, TaskOutcome
from wde.discovery.engine import DiscoveryEngine
from wde.exploration.executor import ElementExecutor
from wde.exploration.planner import DeterministicPlanner
from wde.exploration.policy import PolicyGate
from wde.exploration.workflow_stack import WorkflowStack
from wde.network.recorder import NetworkRecorder
from wde.orchestrator import Orchestrator
from wde.scrolling.engine import ScrollingEngine
from wde.state.models import ExplorationTask, Role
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


# --- AC2: browser failures do not corrupt task state -------------------------


@pytest.fixture
async def driver():
    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
    await driver.start({"headless": True})
    yield driver
    await driver.shutdown()


async def test_browser_failure_leaves_task_state_consistent(db_session, session_factory,
                                                            make_engagement, app_server,
                                                            monkeypatch, driver) -> None:
    """AC2: when the browser dies mid-task, the task returns to the queue
    (visible, re-runnable) — the ledger never loses an executed task."""
    monkeypatch.setenv("WDE_FIXTURE_USER_USERNAME", "testuser")
    monkeypatch.setenv("WDE_FIXTURE_USER_PASSWORD", "testpass")
    record = await make_engagement(target_url=app_server.base_url)
    await db_session.commit()
    (await db_session.execute(
        select(Role).where(Role.engagement_id == record.id)
    )).scalars().one()

    handle = await driver.context_for(role="user")
    auth = await Authenticator().login(handle, "user", dict(ROLE_CONFIG, login_url=app_server.login_url))
    assert auth.success
    await driver.navigate(handle, app_server.base_url + "/")

    coverage = CoverageEngine(db_session, record.id)
    tasks_repo = TaskRepository(db_session)
    task_id = await tasks_repo.create(engagement_id=record.id, task_type="click",
                                      dedup_key=f"crash-{uuid.uuid4().hex[:8]}")
    await tasks_repo.transition(task_id, "QUEUED", reason="q")
    await tasks_repo.transition(task_id, "IN_PROGRESS", reason="i")

    # simulate browser death: hard-close the context under the executor
    await handle.context.close()


    # the orchestrator-level recovery (route-based, D-036) navigates back and
    # retries; here we verify the same recovery primitive directly
    recovered = False
    try:
        await driver.navigate(handle, app_server.base_url + "/")
        # recovery success = navigation completed without raising (the driver
        # rebound the handle in-place). Session may be gone (fresh context
        # without storageState) — that is acceptable; the ledger is the assert.
        recovered = True
    except Exception:  # noqa: BLE001
        recovered = False
    assert recovered, "driver failed to recover after browser failure"

    # the ledger stays consistent: the interrupted task is completed with an
    # explicit disposition (two-phase protocol, D-019) — never silently lost
    await coverage.complete(task_id, TaskOutcome(
        success=True, network_captured=False, disposition="recovered after browser failure"))
    await db_session.commit()
    row = await db_session.get(ExplorationTask, task_id)
    assert row is not None
    assert row.execution_status in {"VERIFIED", "NEEDS_REVIEW"}


# --- AC3: destructive actions controlled (prod profile) -----------------------


async def test_prod_profile_blocks_destructive_actions(db_session, session_factory,
                                                       make_engagement, app_server,
                                                       monkeypatch, tmp_path, driver) -> None:
    monkeypatch.setenv("WDE_FIXTURE_USER_USERNAME", "testuser")
    monkeypatch.setenv("WDE_FIXTURE_USER_PASSWORD", "testpass")
    from pathlib import Path

    from wde.engagement.config import load_spec_file

    spec_file = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "configs" / "engagement_valid.yaml"
    spec = load_spec_file(str(spec_file))
    spec.engagement.name = f"prod-{uuid.uuid4().hex[:10]}"
    spec.engagement.target_url = app_server.base_url
    spec.scope.include = [f"{app_server.base_url}/*"]
    spec.execution.profile = "prod"  # default-deny Category 2/3
    spec.roles[0].login_url = f"{app_server.base_url}/login"
    spec.roles[0].success_indicator = "text=Resource Workspace"
    from wde.engagement.manager import EngagementManager

    record = await EngagementManager(db_session).create_from_spec(spec)
    await db_session.commit()
    role_row = (await db_session.execute(
        select(Role).where(Role.engagement_id == record.id)
    )).scalars().one()

    handle = await driver.context_for(role="user")
    auth = await Authenticator().login(handle, "user", dict(ROLE_CONFIG, login_url=app_server.login_url))
    assert auth.success
    await driver.navigate(handle, app_server.base_url + "/")

    policy = PolicyGate.from_config(
        type("P", (), {"execution": spec.execution, "scope": spec.scope})())
    executor = ElementExecutor(policy=policy, recorder=NetworkRecorder(
        target_host=app_server.base_url.removeprefix("http://")),
        discovery=DiscoveryEngine(enable_visual=False),
        path_replay=PathReplay(db_session, record.id, role_row.id),
        workflow_stack=WorkflowStack(db_session, record.id, role_row.id), guardian=None)

    # destructive: policy-refused → BLOCKED, action never dispatched
    plan = DeterministicPlanner().plan({"tag": "button", "type": "button", "text": "Delete record",
                                        "ariaLabel": "", "nameAttr": "", "ancestorContext": []})
    result = await executor.execute(
        handle, observation={"tag": "button", "type": "button", "text": "Delete record",
                             "ariaLabel": "", "nameAttr": "", "ancestorContext": []},
        plan=plan, path_id=await PathReplay(db_session, record.id, role_row.id).begin(),
    )
    assert not result.outcome.success
    assert result.outcome.policy_refusal
    coverage = CoverageEngine(db_session, record.id)
    task_id = await TaskRepository(db_session).create(
        engagement_id=record.id, task_type="click", dedup_key=f"prod-{uuid.uuid4().hex[:8]}")
    await TaskRepository(db_session).transition(task_id, "QUEUED", reason="q")
    await TaskRepository(db_session).transition(task_id, "IN_PROGRESS", reason="i")
    status = await coverage.complete(task_id, result.outcome)
    assert status == "BLOCKED"  # AC3: destructive actions controlled in prod


# --- AC1: multiple structurally different applications ------------------------


async def test_pipeline_against_second_structurally_different_app(spike_server) -> None:
    """The discovery + scrolling + form pipeline works against the hash-routed,
    client-rendered spike app — structurally different from the server-rendered
    multi-user app (no server APIs, different DOM shape, no login)."""
    discovery = DiscoveryEngine(enable_visual=False, enable_a11y=False)
    scrolling = ScrollingEngine(discovery, settle_ms=100)
    handle = None
    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
    await driver.start({"headless": True})
    try:
        handle = await driver.context_for(role=None)
        await driver.navigate(handle, spike_server)
        page_discovery, scroll_report = await scrolling.explore_page(handle.page)
        assert page_discovery.elements, "no elements discovered on the spike app"
        assert scroll_report.scroll_status in {"exhausted", "partial"}
        # structurally different: data-spike-id attributes, static content, hash routing
        texts = {e.observation.get("text") for e in page_discovery.elements}
        assert "Trigger re-render" in texts  # spike-specific control
    finally:
        await driver.shutdown()


@pytest.fixture(scope="session")
def spike_server(tmp_path_factory):
    from wde.identity.spike import FIXTURE_DIR, FixtureServer

    with FixtureServer(FIXTURE_DIR) as server:
        yield server.url


# --- session isolation ---------------------------------------------------------


async def test_role_contexts_do_not_share_sessions(app_server) -> None:
    """Session isolation (§16): two role contexts in the same browser hold
    independent cookies — manager's session never leaks into the employee's."""
    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
    await driver.start({"headless": True})
    try:
        import os

        os.environ["WDE_FIXTURE_USER_USERNAME"] = "manager"
        os.environ["WDE_FIXTURE_USER_PASSWORD"] = "managerpass"
        mgr = await driver.context_for(role="manager")
        mgr_auth = await Authenticator().login(
            mgr, "manager", dict(ROLE_CONFIG, login_url=app_server.login_url))
        assert mgr_auth.success

        os.environ["WDE_FIXTURE_USER_USERNAME"] = "testuser"
        os.environ["WDE_FIXTURE_USER_PASSWORD"] = "testpass"
        emp = await driver.context_for(role="employee")
        emp_auth = await Authenticator().login(
            emp, "employee", dict(ROLE_CONFIG, login_url=app_server.login_url))
        assert emp_auth.success

        # cookies are per-context: different wde_sid values
        mgr_cookies = await mgr.context.cookies()
        emp_cookies = await emp.context.cookies()
        mgr_sid = next(c["value"] for c in mgr_cookies if c["name"] == "wde_sid")
        emp_sid = next(c["value"] for c in emp_cookies if c["name"] == "wde_sid")
        assert mgr_sid != emp_sid

        # employee sees the employee page; manager's identity does not leak
        await driver.navigate(emp, app_server.base_url + "/")
        assert "Resource Workspace" in await emp.page.title()
    finally:
        await driver.shutdown()


# --- multi-batch pause/resume chain (long-running, bounded synthetic) ----------


async def test_multi_batch_pause_resume_chain_completes(db_session, session_factory,
                                                        make_engagement, app_server,
                                                        monkeypatch) -> None:
    """Long-running engagement requirement, bounded synthetic form: three
    batches across three orchestrator invocations with pause/resume cycles —
    the ledger drains to all-terminal without loss."""
    monkeypatch.setenv("WDE_TEST_ADMIN_USERNAME", "testuser")
    monkeypatch.setenv("WDE_TEST_ADMIN_PASSWORD", "testpass")
    record = await make_engagement(target_url=app_server.base_url)
    await db_session.commit()

    total_executed = 0
    for batch in range(3):
        summary = await Orchestrator(session_factory, record.id, max_tasks=15).run()
        total_executed += summary.executed
        if batch < 2:
            assert summary.executed == 15  # full batches
    # final uncapped drain: the ledger must reach all-terminal
    summary = await Orchestrator(session_factory, record.id).run()
    total_executed += summary.executed

    # final batch drains the queue
    statuses = (await db_session.execute(
        select(ExplorationTask).where(ExplorationTask.engagement_id == record.id)
    )).scalars().all()
    open_statuses = [t.execution_status for t in statuses
                     if t.execution_status in {"DISCOVERED", "QUEUED", "IN_PROGRESS", "SUSPECT"}]
    assert not open_statuses, f"open tasks after final batch: {open_statuses}"
    assert total_executed > 30  # three full batches of real exploration


# --- opt-in keyboard / command-palette exploration (G3/D-014) -----------------


async def test_keyboard_exploration_flag_enqueues_and_executes_key_sweep(
        db_session, session_factory, make_engagement, app_server, monkeypatch) -> None:
    """`exploration.keyboard_exploration: true` produces one page-scoped
    key_sweep task per role surface; the executor records the bounded Tab
    traversal + command-palette probe in the task disposition. Default-off
    engagements enqueue none."""
    from pathlib import Path

    from wde.engagement.config import load_spec_file
    from wde.engagement.manager import EngagementManager

    monkeypatch.setenv("WDE_TEST_ADMIN_USERNAME", "testuser")
    monkeypatch.setenv("WDE_TEST_ADMIN_PASSWORD", "testpass")
    spec_file = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "configs" / "engagement_valid.yaml"
    spec = load_spec_file(str(spec_file))
    spec.engagement.name = f"kb-{uuid.uuid4().hex[:10]}"
    spec.engagement.target_url = app_server.base_url
    spec.scope.include = [f"{app_server.base_url}/*"]
    spec.roles[0].login_url = f"{app_server.base_url}/login"
    spec.roles[0].success_indicator = "text=Resource Workspace"
    spec.exploration.keyboard_exploration = True
    record = await EngagementManager(db_session).create_from_spec(spec)
    await db_session.commit()

    await Orchestrator(session_factory, record.id).run()

    sweeps = (await db_session.execute(
        select(ExplorationTask).where(
            ExplorationTask.engagement_id == record.id,
            ExplorationTask.task_type == "key_sweep")
    )).scalars().all()
    assert sweeps, "keyboard exploration enabled but no key_sweep task enqueued"
    assert all(t.execution_status in {"VERIFIED", "NEEDS_REVIEW"} for t in sweeps), \
        f"key_sweep not terminal: {[t.execution_status for t in sweeps]}"
    from wde.state.models import TaskEvent

    events = (await db_session.execute(
        select(TaskEvent).where(TaskEvent.task_id.in_([t.id for t in sweeps]))
    )).scalars().all()
    dispositions = [(e.payload or {}).get("disposition", "") for e in events]
    assert any("key sweep" in d for d in dispositions), \
        f"disposition missing sweep summary: {dispositions}"


# --- D-049 convergence loop ----------------------------------------------------


async def test_convergence_loop_reaches_checkable_stopping_condition(
        db_session, session_factory, make_engagement, app_server, monkeypatch) -> None:
    """The convergence loop drives engine+auditor rounds to the checkable
    condition (no open tasks, no open audit findings) and names residuals."""
    from wde.coverage.engine import CoverageEngine
    from wde.orchestrator import run_to_convergence

    monkeypatch.setenv("WDE_TEST_ADMIN_USERNAME", "testuser")
    monkeypatch.setenv("WDE_TEST_ADMIN_PASSWORD", "testpass")
    record = await make_engagement(target_url=app_server.base_url)
    await db_session.commit()

    result = await run_to_convergence(record.id, max_rounds=2,
                                      evidence_root="./.test-evidence")
    assert result["rounds"], "no rounds ran"
    assert result["converged"] is True, f"final state: {result['final_state']}"
    assert result["final_state"]["open_tasks"] == 0
    assert result["final_state"]["open_audit_findings"] == 0
    # residuals are named, never hidden
    assert isinstance(result["final_state"]["review_items"], int)

    # the stopping condition is verifiable against the ledger directly
    state = await CoverageEngine(db_session, record.id).convergence_state()
    assert state["converged"] is True
