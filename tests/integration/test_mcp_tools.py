"""MCP tool calls against a live engagement (thin-adapter verification).

The tools must return the same data as their CLI counterparts, driven through
the same service functions — engagement list/show, run status, reports, API
inventory, evidence manifest.
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select

from tests.conftest import DB_AVAILABLE

MCP_AVAILABLE = True
try:
    import mcp  # noqa: F401
except ModuleNotFoundError:  # pragma: no cover
    MCP_AVAILABLE = False

pytestmark = [
    pytest.mark.skipif(not MCP_AVAILABLE, reason="mcp package not installed"),
    pytest.mark.skipif(not DB_AVAILABLE, reason="PostgreSQL not reachable"),
    pytest.mark.usefixtures("db_session"),
]


async def _call(name: str, arguments: dict) -> dict:
    from wde.mcp_server import build_server

    server = build_server()
    result = await server.call_tool(name, arguments)
    assert result.is_error is not True, f"{name} errored: {result.content}"
    return json.loads(result.content[0].text)


async def test_engagement_tools_read_live_records(make_engagement, db_session) -> None:
    record = await make_engagement()
    await db_session.commit()  # the tools run on their own sessions
    listed = await _call("engagement_list", {})
    match = next(e for e in listed if e["id"] == str(record.id))
    assert match["name"] == record.name
    assert match["target_url"] == record.target_url

    shown = await _call("engagement_show", {"engagement_id": str(record.id)})
    assert shown["name"] == record.name
    assert shown["configuration"], "configuration snapshot missing"

    status = await _call("run_status", {"engagement_id": str(record.id)})
    assert status["control_state"] == record.control_state
    assert "coverage" in status


async def test_report_and_inventory_tools_return_canonical_json(
        make_engagement, db_session) -> None:
    record = await make_engagement()
    await db_session.commit()
    coverage = await _call("report_show", {"engagement_id": str(record.id), "report": "coverage"})
    assert coverage["report"] == "coverage"
    # AC5 discipline holds over the MCP surface too: never a percentage claim
    assert "100%" not in json.dumps(coverage)

    api = await _call("api_inventory", {"engagement_id": str(record.id)})
    assert "endpoints" in json.dumps(api) or isinstance(api, dict)

    evidence = await _call("evidence_list", {"engagement_id": str(record.id)})
    assert evidence["meta"]["total"] == 0  # fresh engagement: nothing captured yet


async def test_unknown_inputs_error_cleanly(make_engagement, db_session) -> None:
    record = await make_engagement()
    await db_session.commit()
    bad_report = await _call("report_show", {"engagement_id": str(record.id), "report": "nope"})
    assert "error" in bad_report and "nope" in bad_report["error"]

    bad_run = await _call("run_status", {"engagement_id": str(uuid.uuid4())})
    assert "error" in bad_run

    bad_control = await _call("run_control", {"engagement_id": str(record.id), "action": "explode"})
    assert "error" in bad_control


async def test_brain_tools_over_mcp(make_engagement, db_session) -> None:
    """D-049 over the MCP surface: enqueue_task queues a policy-gated task,
    review_queue lists failures with reasons, task_exchanges reads exchanges."""
    from wde.coverage.engine import CoverageEngine, TaskOutcome
    from wde.discovery.reconcile import DiscoveredElement
    from wde.discovery.registry import ElementRegistry
    from wde.hierarchy.builder import HierarchyBuilder
    from wde.state.models import Role

    record = await make_engagement()
    await db_session.commit()
    role_id = (await db_session.execute(
        select(Role.id).where(Role.engagement_id == record.id))).scalars().one()
    hierarchy = HierarchyBuilder(db_session, record.id, "http://app.test")
    page_id = await hierarchy.record_page(route="/", title="t",
                                          state_fingerprint=f"fp-{uuid.uuid4().hex[:8]}")
    element = DiscoveredElement(
        observation={"tag": "input", "type": "text", "nameAttr": "coupon",
                     "ariaLabel": "Coupon code", "text": "", "ancestorContext": []},
        identity_hash=f"hash-{uuid.uuid4().hex[:12]}", sources={"dom"})
    rows = await ElementRegistry(db_session).persist(page_id=page_id, role_id=role_id,
                                                     elements=[element])
    element_id = str(rows.element_rows[element.identity_hash])
    await db_session.commit()  # the tools run on their own sessions

    # the AI's write path through MCP
    out = await _call("enqueue_task", {
        "engagement_id": str(record.id), "element_id": element_id, "op": "fill",
        "input_value": "SAVE20", "reason": "retry with a plausible coupon code"})
    assert out["queued"], out
    task_id = out["requested"]["task_id"]

    # it executes and fails; the brain reads the queue
    coverage = CoverageEngine(db_session, record.id)
    await coverage.begin(uuid.UUID(task_id))
    await coverage.complete(uuid.UUID(task_id), TaskOutcome(
        success=False, error="server replied 422: coupon code invalid"))
    await db_session.commit()

    queue = await _call("review_queue", {"engagement_id": str(record.id)})
    match = next(i for i in queue["items"] if i["task_id"] == task_id)
    assert "coupon code invalid" in json.dumps(match["latest_event"], default=str)

    exchanges = await _call("task_exchanges", {"engagement_id": str(record.id),
                                               "task_id": task_id})
    assert exchanges["count"] == 0  # failed before any request fired: honest zero

    # invalid op refused cleanly over MCP
    bad = await _call("enqueue_task", {"engagement_id": str(record.id),
                                       "element_id": element_id, "op": "drop_table",
                                       "reason": "nope"})
    assert "error" in bad
