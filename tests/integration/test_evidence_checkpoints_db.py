"""Evidence store integrity + checkpoint infrastructure."""

from __future__ import annotations

import pytest

from wde.state.checkpoints import CheckpointManager
from wde.state.repository import LlmUsageRepository

pytestmark = [pytest.mark.usefixtures("db_session")]


async def test_evidence_roundtrip_and_dedupe(db_session, session_factory, make_engagement, evidence_root) -> None:
    from wde.evidence.store import EvidenceStore

    record = await make_engagement()
    await db_session.commit()  # engagement must be visible to the store's own transactions
    store = EvidenceStore(evidence_root, session_factory, record.id)
    ref1 = await store.put(b"screenshot-bytes", evidence_type="screenshot")
    ref2 = await store.put(b"screenshot-bytes", evidence_type="screenshot")  # identical content
    assert ref1.id == ref2.id and ref1.sha256 == ref2.sha256  # content-addressed dedup
    assert store.get(ref1.path) == b"screenshot-bytes"

    report = await store.verify()
    assert report == {"total": 1, "ok": 1, "missing": 0, "corrupt": 0, "integrity": "pass"}


async def test_evidence_detects_corruption(db_session, session_factory, make_engagement, evidence_root) -> None:
    from pathlib import Path

    from wde.evidence.store import EvidenceStore

    record = await make_engagement()
    await db_session.commit()
    store = EvidenceStore(evidence_root, session_factory, record.id)
    ref = await store.put(b"important evidence", evidence_type="screenshot")
    Path(ref.path).write_bytes(b"tampered")  # simulate tampering

    report = await store.verify()
    assert report["corrupt"] == 1 and report["integrity"] == "fail"


async def test_evidence_prune_removes_files_keeps_manifest(db_session, session_factory, make_engagement, evidence_root) -> None:
    from pathlib import Path

    from sqlalchemy import select

    from wde.evidence.store import EvidenceStore
    from wde.state.models import Evidence

    record = await make_engagement()
    await db_session.commit()
    store = EvidenceStore(evidence_root, session_factory, record.id)
    ref = await store.put(b"body-json", evidence_type="response_body")
    removed = await store.prune(["response_body"])
    assert removed == 1
    assert not Path(ref.path).exists()
    async with session_factory() as reader:
        rows = (await reader.execute(select(Evidence).where(Evidence.engagement_id == record.id))).scalars().all()
    assert len(rows) == 1  # manifest retained (D-016)


async def test_checkpoint_save_and_latest(db_session, make_engagement) -> None:
    record = await make_engagement()
    manager = CheckpointManager(db_session, record.id)
    assert await manager.resume_context() is None

    await manager.checkpoint(workflow_state={"step": 1})
    id2 = await manager.checkpoint(workflow_state={"step": 2})
    latest = await manager.resume_context()
    assert latest is not None
    assert latest.checkpoint_id == id2
    assert latest.workflow_state == {"step": 2}


async def test_llm_usage_ledger_accumulates(db_session, make_engagement) -> None:
    record = await make_engagement()
    usage = LlmUsageRepository(db_session)
    await usage.record(
        engagement_id=record.id, role="classifier", provider="openai-compatible",
        model="m", purpose="test", input_tokens=100, output_tokens=50, estimated_cost=0.2,
    )
    await usage.record(
        engagement_id=record.id, role="planner", provider="anthropic",
        model="m", purpose="test", input_tokens=10, output_tokens=5, estimated_cost=0.05,
    )
    assert await usage.total_cost(record.id) == pytest.approx(0.25, abs=1e-9)
