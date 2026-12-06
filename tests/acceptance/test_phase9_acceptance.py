"""Phase 9 acceptance criteria (plan.md §16 Phase 9).

1. Every discovered functionality has a status.
2. Every completed functionality has evidence.
3. Pending and blocked work is visible from the CLI.
4. Every engagement produces an LLM usage and cost report by task, model and
   engagement.
5. No unsupported 100% completion claim is generated.
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select

from tests.conftest import PLAYWRIGHT_AVAILABLE
from wde.coverage.engine import CoverageEngine, TaskOutcome
from wde.orchestrator import Orchestrator
from wde.reporting.exporters import export_report
from wde.reporting.service import ReportingService
from wde.state.models import (
    ExplorationTask,
    LlmUsage,
    TaskEvent,
)

pytestmark = [
    pytest.mark.skipif(not PLAYWRIGHT_AVAILABLE, reason="Playwright browsers not installed"),
    pytest.mark.usefixtures("db_session"),
]


@pytest.fixture
async def run_engagement(db_session, session_factory, make_engagement, app_server, monkeypatch):
    monkeypatch.setenv("WDE_TEST_ADMIN_USERNAME", "testuser")
    monkeypatch.setenv("WDE_TEST_ADMIN_PASSWORD", "testpass")
    record = await make_engagement(target_url=app_server.base_url)
    await db_session.commit()
    summary = await Orchestrator(session_factory, record.id, max_tasks=250).run()
    return record, summary


async def test_ac1_every_functionality_has_a_status(db_session, run_engagement) -> None:
    record, _ = run_engagement
    service = ReportingService(db_session, record.id)
    report = await service.functionality_report()

    assert report["meta"]["elements"] > 0
    for row in report["rows"]:
        assert row["task_status"], f"element {row['element_id']} has no status"
    # statuses reference real exploration states, not placeholders
    assert any("VERIFIED" in r["task_status"] for r in report["rows"])


async def test_ac2_completed_functionalities_have_evidence(db_session, run_engagement) -> None:
    record, _ = run_engagement
    tasks = (await db_session.execute(
        select(ExplorationTask).where(ExplorationTask.engagement_id == record.id)
    )).scalars().all()
    verified = [t for t in tasks if t.execution_status == "VERIFIED"]
    assert verified, "no VERIFIED tasks"

    # evidence trail: every VERIFIED task has transition events in task_events
    event_tasks = (await db_session.execute(
        select(TaskEvent.task_id).distinct()
    )).scalars().all()
    event_ids = set(event_tasks)
    for task in verified:
        assert task.id in event_ids, f"VERIFIED task {task.id} has no audit trail"


async def test_ac3_pending_and_blocked_visible_from_cli(db_session, session_factory,
                                                        run_engagement, monkeypatch) -> None:
    from wde.state.repository import TaskRepository

    record, _ = run_engagement
    repo = TaskRepository(db_session)
    queued_id = await repo.create(engagement_id=record.id, task_type="click",
                                  dedup_key=f"vis-q-{uuid.uuid4().hex[:8]}")
    await repo.transition(queued_id, "QUEUED", reason="pending")
    blocked_id = await repo.create(engagement_id=record.id, task_type="click",
                                   dedup_key=f"vis-b-{uuid.uuid4().hex[:8]}")
    await repo.transition(blocked_id, "QUEUED", reason="q")
    await repo.transition(blocked_id, "IN_PROGRESS", reason="i")
    coverage = CoverageEngine(db_session, record.id)
    await coverage.complete(blocked_id, TaskOutcome(
        success=False, policy_refusal="blocked for visibility test"))
    await db_session.commit()

    import os
    import subprocess
    import sys

    env = dict(os.environ, WDE_DATABASE_URL=os.environ.get(
        "WDE_DATABASE_URL", "postgresql+asyncpg://wde:wde@localhost:5433/wde"))
    proc = subprocess.run(
        [sys.executable, "-m", "wde.cli.app", "report", "show", "coverage",
         "--engagement", str(record.id)],
        capture_output=True, text=True, env=env, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert '"completion": "partial"' in proc.stdout
    assert '"QUEUED"' in proc.stdout and '"BLOCKED"' in proc.stdout


async def test_ac4_cost_report_per_engagement(db_session, session_factory, make_engagement, app_server):
    record = await make_engagement()
    db_session.add(LlmUsage(
        engagement_id=record.id, role="classifier", provider="openai-compatible",
        model="test-model", purpose="probe", input_tokens=1000, output_tokens=500,
        estimated_cost=0.25,
    ))
    db_session.add(LlmUsage(
        engagement_id=record.id, role="planner", provider="openai-compatible",
        model="test-model", purpose="plan", input_tokens=2000, output_tokens=100,
        estimated_cost=0.10,
    ))
    await db_session.commit()

    service = ReportingService(db_session, record.id)
    report = await service.cost_report()
    assert report["meta"]["engagement_total_cost"] == pytest.approx(0.35, abs=1e-6)
    assert report["meta"]["by_model"]["openai-compatible/test-model"]["calls"] == 2
    rows_by_role = {r["role"] for r in report["rows"]}
    assert rows_by_role == {"classifier", "planner"}
    # per-task attribution columns exist (§12: by task, model and engagement)
    assert all("task_id" in r for r in report["rows"])

    # zero-usage engagement still produces the report (§16 Phase 9 AC4)
    empty = await make_engagement()
    empty_report = await ReportingService(db_session, empty.id).cost_report()
    assert empty_report["meta"]["engagement_total_cost"] == 0.0


async def test_ac5_no_unsupported_completion_claim(db_session, session_factory,
                                                   make_engagement, app_server,
                                                   monkeypatch) -> None:
    # capped run: work remains → completion MUST be partial, no 100% claim
    monkeypatch.setenv("WDE_TEST_ADMIN_USERNAME", "testuser")
    monkeypatch.setenv("WDE_TEST_ADMIN_PASSWORD", "testpass")
    record = await make_engagement(target_url=app_server.base_url)
    await db_session.commit()
    await Orchestrator(session_factory, record.id, max_tasks=3).run()

    service = ReportingService(db_session, record.id)
    report = await service.coverage_report()
    assert report["meta"]["completion"] == "partial"
    serialized = json.dumps(report)
    assert "100%" not in serialized
    assert '"completion": "complete"' not in serialized


async def test_report_exporters_json_csv_html_xlsx(db_session, run_engagement, tmp_path) -> None:
    service = ReportingService(db_session, run_engagement[0].id)
    report = await service.functionality_report()

    for fmt in ("json", "csv", "html", "xlsx"):
        out = tmp_path / f"functionality.{fmt}"
        written = export_report(report, out, fmt=fmt)
        assert written.exists() and written.stat().st_size > 0, f"{fmt} export empty"

    # JSON canonical round-trips
    loaded = json.loads((tmp_path / "functionality.json").read_text())
    assert loaded["report"] == "functionality"
    # CSV has a header + rows
    csv_text = (tmp_path / "functionality.csv").read_text()
    assert "element_id" in csv_text
    # HTML is a table
    html_text = (tmp_path / "functionality.html").read_text()
    assert "<table>" in html_text


async def test_redaction_in_exports(db_session, run_engagement, tmp_path, monkeypatch) -> None:
    """§6.6: exports must not leak sensitive values (passwords, auth headers)."""
    from wde.exploration.executor import ElementExecutor  # noqa: F401 (flow parity)

    service = ReportingService(db_session, run_engagement[0].id)
    forms = await service.forms_report()
    out = tmp_path / "forms.json"
    export_report(forms, out, fmt="json")
    text = out.read_text()
    assert "testpass" not in text and "managerpass" not in text
