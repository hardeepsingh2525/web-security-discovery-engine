"""Phase 4 acceptance criteria (plan.md §16 Phase 4).

1. Explore all discovered safe controls.
2. Discover nested functionality.
3. Resume unfinished tasks.
4. Every task records an expected_network_evidence disposition.
5. Never silently skip pending functionality (every task carries an explicit
   terminal state or disposition).
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from tests.conftest import PLAYWRIGHT_AVAILABLE
from wde.coverage.engine import CoverageEngine
from wde.orchestrator import Orchestrator
from wde.state.models import ExplorationTask, InteractiveElement
from wde.state.repository import TaskRepository

pytestmark = [
    pytest.mark.skipif(not PLAYWRIGHT_AVAILABLE, reason="Playwright browsers not installed"),
    pytest.mark.usefixtures("db_session"),
]

TERMINAL = {"VERIFIED", "NEEDS_REVIEW", "BLOCKED", "FAILED", "NOT_APPLICABLE"}
OPEN = {"DISCOVERED", "QUEUED", "IN_PROGRESS", "SUSPECT"}


@pytest.fixture
async def engagement(db_session, make_engagement, app_server):
    record = await make_engagement(target_url=app_server.base_url)
    await db_session.commit()
    return record


async def _all_tasks(session, engagement_id):
    # populate_existing: the identity map may hold stale instances across the
    # orchestrator's separate-session writes — always read fresh rows
    rows = (await session.execute(
        select(ExplorationTask).where(ExplorationTask.engagement_id == engagement_id)
        .execution_options(populate_existing=True)
    )).scalars().all()
    return list(rows)


async def _engagement_elements(session, engagement_id):
    """All element rows belonging to the engagement (via page → node chain)."""
    from wde.state.models import ApplicationNode, Page

    rows = (await session.execute(
        select(InteractiveElement)
        .join(Page, InteractiveElement.page_id == Page.id)
        .join(ApplicationNode, Page.application_node_id == ApplicationNode.id)
        .where(ApplicationNode.engagement_id == engagement_id)
        .execution_options(populate_existing=True)
    )).scalars().all()
    return list(rows)


async def test_ac1_ac4_ac5_full_run_explores_safe_controls(
    db_session, session_factory, engagement, app_server, monkeypatch
) -> None:
    # the engagement YAML references credentials_ref WDE_TEST_ADMIN (D-028:
    # {REF}_USERNAME / {REF}_PASSWORD in the environment)
    monkeypatch.setenv("WDE_TEST_ADMIN_USERNAME", "testuser")
    monkeypatch.setenv("WDE_TEST_ADMIN_PASSWORD", "testpass")
    orchestrator = Orchestrator(session_factory, engagement.id, max_tasks=250)
    summary = await orchestrator.run()

    assert summary.executed > 0
    assert summary.verified > 0
    assert not summary.paused and not summary.stopped

    tasks = await _all_tasks(db_session, engagement.id)
    assert tasks, "no tasks were enqueued"

    # AC5: every task reaches a terminal state or an explicit disposition —
    # nothing left silently pending
    statuses = [t.execution_status for t in tasks]
    assert not any(s in OPEN for s in statuses), f"open tasks remain: {statuses}"

    # AC4: every task carries a valid expected_network_evidence disposition
    assert all(t.expected_network_evidence in {"none", "unknown", "required"} for t in tasks)

    # engagement summary agrees with the row set
    summary_after = await CoverageEngine(db_session, engagement.id).engagement_summary()
    assert summary_after["total"] == len(tasks)


async def test_ac2_nested_functionality_discovered_and_explored(
    db_session, session_factory, engagement, app_server, monkeypatch
) -> None:
    # the engagement YAML references credentials_ref WDE_TEST_ADMIN (D-028:
    # {REF}_USERNAME / {REF}_PASSWORD in the environment)
    monkeypatch.setenv("WDE_TEST_ADMIN_USERNAME", "testuser")
    monkeypatch.setenv("WDE_TEST_ADMIN_PASSWORD", "testpass")
    await Orchestrator(session_factory, engagement.id, max_tasks=250).run()

    elements = await _engagement_elements(db_session, engagement.id)
    obs_texts = {
        str((e.selector_candidates or {}).get("observation", {}).get("text", ""))
        for e in elements
    }
    assert "Submit Request" in obs_texts, (
        f"modal surface was not discovered; sample texts: {sorted(t for t in obs_texts if t)[:25]}")

    with_prereq = [e for e in elements if (e.selector_candidates or {}).get("prerequisite")]
    assert with_prereq, "modal elements carry no path-replay prerequisite"

    # those nested tasks reached explicit terminal states — executed via
    # path-replay restoration, or failed visibly; never silently skipped
    element_ids = {e.id for e in with_prereq}
    tasks = await _all_tasks(db_session, engagement.id)
    nested_tasks = [t for t in tasks if t.element_id in element_ids]
    assert nested_tasks
    assert all(t.execution_status in TERMINAL for t in nested_tasks)


async def test_ac3_resume_reconciles_unfinished_tasks(
    db_session, session_factory, engagement, app_server, monkeypatch
) -> None:
    # the engagement YAML references credentials_ref WDE_TEST_ADMIN (D-028:
    # {REF}_USERNAME / {REF}_PASSWORD in the environment)
    monkeypatch.setenv("WDE_TEST_ADMIN_USERNAME", "testuser")
    monkeypatch.setenv("WDE_TEST_ADMIN_PASSWORD", "testpass")

    # capped run leaves work pending
    summary = await Orchestrator(session_factory, engagement.id, max_tasks=5).run()
    assert summary.executed == 5
    tasks = await _all_tasks(db_session, engagement.id)
    assert any(t.execution_status == "QUEUED" for t in tasks)

    # simulated crash: one queued task is dispatched with an intent, never completes
    tasks_repo = TaskRepository(db_session)
    victim = next(t for t in tasks if t.execution_status == "QUEUED")
    await tasks_repo.transition(victim.id, "IN_PROGRESS", reason="dispatched by orchestrator")
    await tasks_repo.record_intent(victim.id, {"action": "click", "target": {"tag": "button"}})
    await db_session.commit()

    # resume: SUSPECT reconciliation first, then the remaining queue drains
    resumed = await Orchestrator(session_factory, engagement.id).run(resume=True)
    assert any("suspect" in note.lower() for note in resumed.notes)

    tasks_after = await _all_tasks(db_session, engagement.id)
    statuses = [t.execution_status for t in tasks_after]
    assert not any(s in OPEN for s in statuses), (
        f"open tasks remain after resume: {statuses}; "
        f"executed={resumed.executed} paused={resumed.paused} stopped={resumed.stopped} "
        f"notes_tail={resumed.notes[-6:]}")
    assert resumed.executed > 0


async def test_ac4_dispositions_present_after_partial_run(
    db_session, session_factory, engagement, app_server, monkeypatch
) -> None:
    monkeypatch.setenv("WDE_TEST_ADMIN_USERNAME", "testuser")
    monkeypatch.setenv("WDE_TEST_ADMIN_PASSWORD", "testpass")
    await Orchestrator(session_factory, engagement.id, max_tasks=3).run()
    tasks = await _all_tasks(db_session, engagement.id)
    assert tasks
    assert all(t.expected_network_evidence in {"none", "unknown", "required"} for t in tasks)
    # capped run intentionally leaves queued work — visible, not silent
    assert any(t.execution_status == "QUEUED" for t in tasks)
