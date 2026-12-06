"""Task lifecycle: deterministic queue, legal transitions, audit events, dedup, intent."""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy.exc
from sqlalchemy import select

from wde.errors import DatabaseError
from wde.state.repository import TaskRepository

pytestmark = [pytest.mark.usefixtures("db_session")]


async def test_full_legal_transition_chain_writes_audit_events(db_session, make_engagement) -> None:
    record = await make_engagement()
    tasks = TaskRepository(db_session)
    task_id = await tasks.create(engagement_id=record.id, task_type="click", dedup_key=f"k-{uuid.uuid4().hex}")

    await tasks.transition(task_id, "QUEUED", reason="reconciliation complete")
    await tasks.transition(task_id, "IN_PROGRESS", reason="dispatched")
    await tasks.transition(task_id, "VERIFIED", reason="evidence gate passed")

    events = await tasks.events(task_id)
    assert [e.to_status for e in events] == ["DISCOVERED", "QUEUED", "IN_PROGRESS", "VERIFIED"]
    transitions = [e for e in events if e.event_type == "transition"]
    assert all(e.actor == "coverage_engine" for e in transitions)  # TD-011


async def test_illegal_transition_rejected(db_session, make_engagement) -> None:
    record = await make_engagement()
    tasks = TaskRepository(db_session)
    task_id = await tasks.create(engagement_id=record.id, task_type="click")
    with pytest.raises(DatabaseError, match="DISCOVERED -> VERIFIED"):
        await tasks.transition(task_id, "VERIFIED", reason="cheating")


async def test_queue_is_deterministic_by_priority_then_created_at(db_session, make_engagement) -> None:
    record = await make_engagement()
    tasks = TaskRepository(db_session)
    low = await tasks.create(engagement_id=record.id, task_type="click", priority=50)
    high_priority = await tasks.create(engagement_id=record.id, task_type="click", priority=10)
    await tasks.transition(low, "QUEUED", reason="queued")
    await tasks.transition(high_priority, "QUEUED", reason="queued")
    first = await tasks.next_queued(record.id)
    assert first.id == high_priority  # priority 10 before 50
    await tasks.transition(high_priority, "IN_PROGRESS", reason="dispatch")
    first = await tasks.next_queued(record.id)
    assert first.id == low


async def test_dedup_key_returns_existing_task(db_session, make_engagement) -> None:
    record = await make_engagement()
    tasks = TaskRepository(db_session)
    key = f"row-edit-{uuid.uuid4().hex[:8]}"
    a = await tasks.create(engagement_id=record.id, task_type="click", dedup_key=key)
    b = await tasks.create(engagement_id=record.id, task_type="click", dedup_key=key)
    assert a == b  # P14: duplicate task prevention


async def test_intent_record_is_two_phase(db_session, make_engagement) -> None:
    record = await make_engagement()
    tasks = TaskRepository(db_session)
    task_id = await tasks.create(engagement_id=record.id, task_type="click")
    await tasks.transition(task_id, "QUEUED", reason="queued")
    await tasks.transition(task_id, "IN_PROGRESS", reason="dispatch")
    await tasks.record_intent(task_id, {"action": "click", "target": "btn-create", "path_pos": 3})

    from wde.state.models import ExplorationTask

    row = (await db_session.execute(
        select(ExplorationTask).where(ExplorationTask.id == task_id)
    )).scalar_one()
    assert row.intent["target"] == "btn-create"
    events = await tasks.events(task_id)
    assert any(e.event_type == "intent" for e in events)


async def test_expected_network_evidence_check_constraint(db_session, make_engagement) -> None:
    record = await make_engagement()
    tasks = TaskRepository(db_session)
    with pytest.raises(sqlalchemy.exc.IntegrityError):
        await tasks.create(
            engagement_id=record.id, task_type="click", expected_network_evidence="sometimes"
        )
    await db_session.rollback()  # intentional violation; restore session
