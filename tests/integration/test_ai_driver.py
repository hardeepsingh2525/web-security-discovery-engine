"""AI-driver services (D-049): the brain's senses and its only write path.

Verifies the invariant end-to-end at the service level: reads are redacted,
requests become dedup-keyed QUEUED tasks through the CoverageEngine (TD-011),
identical re-requests collapse, and invalid requests are refused.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from tests.conftest import DB_AVAILABLE

pytestmark = [
    pytest.mark.skipif(not DB_AVAILABLE, reason="PostgreSQL not reachable"),
    pytest.mark.usefixtures("db_session"),
]


async def _make_element(db_session, record) -> uuid.UUID:
    """A minimal element row on a real page node (role-scoped, RF-1)."""
    from wde.discovery.reconcile import DiscoveredElement
    from wde.discovery.registry import ElementRegistry
    from wde.hierarchy.builder import HierarchyBuilder
    from wde.state.models import Role

    role_id = (await db_session.execute(
        select(Role.id).where(Role.engagement_id == record.id)
    )).scalars().one()
    hierarchy = HierarchyBuilder(db_session, record.id, "http://app.test")
    page_id = await hierarchy.record_page(route="/", title="t", state_fingerprint=f"fp-{uuid.uuid4().hex[:8]}")
    element = DiscoveredElement(
        observation={"tag": "input", "type": "text", "nameAttr": "coupon",
                     "ariaLabel": "Coupon code", "text": "", "ancestorContext": []},
        identity_hash=f"hash-{uuid.uuid4().hex[:12]}",
        sources={"dom"},
    )
    result = await ElementRegistry(db_session).persist(page_id=page_id, role_id=role_id,
                                                       elements=[element])
    return result.element_rows[element.identity_hash]


async def test_enqueue_request_becomes_queued_task_with_intent(db_session, make_engagement) -> None:
    from wde.ai.driver import enqueue_ai_task
    from wde.state.models import ExplorationTask

    record = await make_engagement()
    await db_session.commit()
    element_id = await _make_element(db_session, record)

    out = await enqueue_ai_task(
        db_session, record.id, element_id=str(element_id), op="fill",
        input_value="SAVE20", reason="declared pattern failed server-side; retry with a plausible code")
    await db_session.commit()

    assert out["queued"], "AI request was not queued by the CoverageEngine"
    row = await db_session.get(ExplorationTask, uuid.UUID(out["requested"]["task_id"]))
    assert row is not None and row.execution_status == "QUEUED"
    assert row.intent["source"] == "ai"
    assert row.intent["input_value"] == "SAVE20"
    assert row.dedup_key.startswith("fill:ai:")
    assert "ai" in row.dedup_key and "SAVE20" in row.dedup_key


async def test_identical_request_collapses_on_dedup(db_session, make_engagement) -> None:
    from wde.ai.driver import enqueue_ai_task

    record = await make_engagement()
    await db_session.commit()
    element_id = await _make_element(db_session, record)

    first = await enqueue_ai_task(db_session, record.id, element_id=str(element_id),
                                  op="fill", input_value="SAVE20", reason="r1")
    second = await enqueue_ai_task(db_session, record.id, element_id=str(element_id),
                                   op="fill", input_value="SAVE20", reason="r2")
    assert first["requested"]["task_id"] == second["requested"]["task_id"], \
        "identical re-request must collapse onto the dedup key, not spawn tasks"


async def test_invalid_requests_are_refused(db_session, make_engagement) -> None:
    from wde.ai.driver import enqueue_ai_task

    record = await make_engagement()
    await db_session.commit()
    element_id = await _make_element(db_session, record)

    with pytest.raises(Exception, match="not an allowed exploration operation"):
        await enqueue_ai_task(db_session, record.id, element_id=str(element_id),
                              op="delete_record", reason="r")
    with pytest.raises(Exception, match="reason is required"):
        await enqueue_ai_task(db_session, record.id, element_id=str(element_id),
                              op="click", reason="   ")
    with pytest.raises(Exception, match="not found"):
        await enqueue_ai_task(db_session, record.id, element_id=str(uuid.uuid4()),
                              op="click", reason="r")


async def test_review_queue_lists_problem_tasks_with_context(db_session, make_engagement) -> None:
    from wde.ai.driver import enqueue_ai_task, review_queue
    from wde.coverage.engine import CoverageEngine, TaskOutcome

    record = await make_engagement()
    await db_session.commit()
    element_id = await _make_element(db_session, record)
    requested = await enqueue_ai_task(db_session, record.id, element_id=str(element_id),
                                      op="fill", input_value="SAVE20", reason="retry")
    task_id = uuid.UUID(requested["requested"]["task_id"])

    # the task executes and fails with an explicit reason
    coverage = CoverageEngine(db_session, record.id)
    await coverage.begin(task_id)
    status = await coverage.complete(task_id, TaskOutcome(
        success=False, error="server replied 422: coupon code invalid"))
    await db_session.commit()
    assert status == "FAILED"

    queue = await review_queue(db_session, record.id)
    match = next(i for i in queue["items"] if i["task_id"] == str(task_id))
    assert match["status"] == "FAILED"
    assert match["element"]["ariaLabel"] == "Coupon code"
    assert "coupon code invalid" in json_dumps(match["latest_event"]), \
        "failure reason missing from the review queue"


def json_dumps(value) -> str:
    import json

    return json.dumps(value, default=str)


async def test_task_exchanges_returns_redacted_bodies(db_session, session_factory,
                                                      make_engagement, evidence_root) -> None:
    from wde.ai.driver import enqueue_ai_task, task_exchanges
    from wde.evidence.store import EvidenceStore
    from wde.state.models import ApiEndpoint, ApiObservation

    record = await make_engagement()
    await db_session.commit()
    element_id = await _make_element(db_session, record)
    task_id = uuid.UUID((await enqueue_ai_task(
        db_session, record.id, element_id=str(element_id), op="fill",
        input_value="SAVE20", reason="retry"))["requested"]["task_id"])

    store = EvidenceStore(evidence_root, session_factory, record.id)
    request_ref = (await store.put(b'{"coupon": "SAVE20"}',
                                   evidence_type="request_body")).id
    response_ref = (await store.put(b'{"error": "coupon code invalid"}',
                                    evidence_type="response_body")).id

    endpoint = ApiEndpoint(engagement_id=record.id, host="app.test", method="POST",
                           endpoint_path="/api/coupon", path_template="/api/coupon",
                           content_type="application/json")
    db_session.add(endpoint)
    await db_session.flush()
    db_session.add(ApiObservation(
        api_endpoint_id=endpoint.id, task_id=task_id,
        request_headers={"Content-Type": "application/json",
                         "Authorization": "Bearer sk-secret-token"},
        request_body_ref=request_ref, request_body_hash="h1",
        response_status=422, response_headers={}, response_body_ref=response_ref,
        correlation_confidence=0.9, attribution="action",
    ))
    await db_session.commit()

    out = await task_exchanges(db_session, session_factory, evidence_root,
                               record.id, task_id)
    assert out["count"] == 1
    ex = out["exchanges"][0]
    assert ex["endpoint"] == "POST /api/coupon"
    assert ex["response_status"] == 422 and ex["attribution"] == "action"
    assert "coupon code invalid" in (ex["response_body"] or "")
    assert "SAVE20" in (ex["request_body"] or "")          # test data survives redaction
    assert "sk-secret-token" not in str(ex["request_headers"])  # secrets do not
