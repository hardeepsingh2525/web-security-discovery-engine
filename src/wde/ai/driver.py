"""AI-driver services (D-049): what the brain may read, and its only write path.

Inviolable invariant: the AI can **read** anything (task exchanges, review
queue, reports) and can **request** work — but every request enters the ledger
as a task through the same propose→queue→execute pipeline as any other
(TD-011). There is no raw-HTTP send capability here and no path around
PolicyGate: execution only happens when the Orchestrator runs.

Tasks proposed by the AI carry `dedup_key` = ``op:ai:<identity>:<value-slug>``
(identical re-requests collapse) and persist the requested value in the task's
``intent`` JSONB (``source: ai``), which the executor honours as a value
override — the planner's default test value is replaced by the AI's.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wde.errors import WdeError
from wde.logging_setup import _redact_list as redact_list
from wde.logging_setup import _redact_mapping as redact_mapping
from wde.logging_setup import get_logger

if TYPE_CHECKING:  # pragma: no cover - typing only
    from wde.evidence.store import EvidenceStore

log = get_logger(__name__)

# ops the planner/executor support — the AI may request nothing else
ALLOWED_OPS = {"click", "fill", "select", "hover", "focus", "upload", "dropzone",
               "drag", "key_sweep"}
MAX_REASON_LENGTH = 500
MAX_EXCHANGES = 10
MAX_BODY_CHARS = 4000


def _slug(value: str | None) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", (value or "default"))[:40]
    return cleaned.strip("-") or "default"


async def _element_for(session: AsyncSession, element_id: uuid.UUID):
    from wde.state.models import InteractiveElement

    return await session.get(InteractiveElement, element_id)


async def _task_for(session: AsyncSession, engagement_id: uuid.UUID, task_id: uuid.UUID):
    from wde.state.models import ExplorationTask

    row = await session.get(ExplorationTask, task_id)
    if row is None or row.engagement_id != engagement_id:
        raise WdeError(f"task {task_id} not found in engagement {engagement_id}")
    return row


def _redacted_body(raw: bytes | None) -> str | None:
    """Serve an evidence body for reasoning: decoded, redacted, bounded.
    Secrets (credential keys/patterns) are masked by the central processors;
    test values like ``wt-…`` survive so the brain can reason about them."""
    if raw is None:
        return None
    text = raw.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return redact_mapping({"body": text})["body"][:MAX_BODY_CHARS]
    if isinstance(parsed, dict):
        return json.dumps(redact_mapping(parsed), default=str)[:MAX_BODY_CHARS]
    if isinstance(parsed, list):
        return json.dumps(redact_list(parsed), default=str)[:MAX_BODY_CHARS]
    return str(parsed)[:MAX_BODY_CHARS]


async def review_queue(session: AsyncSession, engagement_id: uuid.UUID) -> dict:
    """The brain's reading list: tasks that need judgment, with their evidence
    pointers and element context. Redacted like every ordinary record (§6.6)."""
    from wde.state.models import ExplorationTask, TaskEvent

    rows = (await session.execute(
        select(ExplorationTask).where(
            ExplorationTask.engagement_id == engagement_id,
            ExplorationTask.execution_status.in_(
                {"NEEDS_REVIEW", "FAILED", "BLOCKED", "SUSPECT"}),
        ).order_by(ExplorationTask.created_at)
    )).scalars().all()

    # failure/verdict reasons live on the latest transition event (the blocker
    # column only carries policy refusals) — fetch them in one query
    latest_reasons: dict[uuid.UUID, dict] = {}
    if rows:
        events = (await session.execute(
            select(TaskEvent).where(
                TaskEvent.task_id.in_([t.id for t in rows]),
                TaskEvent.to_status.isnot(None),
            ).order_by(TaskEvent.created_at)
        )).scalars().all()
        for e in events:
            latest_reasons[e.task_id] = {
                "to_status": e.to_status, "reason": e.reason, "payload": e.payload or {},
            }

    items = []
    for t in rows:
        observation: dict = {}
        if t.element_id is not None:
            element = await _element_for(session, t.element_id)
            if element is not None:
                observation = (element.selector_candidates or {}).get("observation", {}) or {}
        items.append({
            "task_id": str(t.id),
            "status": t.execution_status,
            "op": t.task_type,
            "element_id": str(t.element_id) if t.element_id else None,
            "element": {k: observation.get(k) for k in
                        ("tag", "ariaLabel", "text", "type", "nameAttr")},
            "blocker": redact_mapping(t.blocker or {}),
            "latest_event": redact_mapping(latest_reasons.get(t.id, {})),
            "intent": redact_mapping(t.intent or {}),
            "retry_count": t.retry_count,
            "dedup_key": t.dedup_key,
        })
    out = {
        "engagement_id": str(engagement_id),
        "count": len(items),
        "items": redact_list(items),
        "note": "resolve items by requesting targeted work via enqueue_task; "
                "every request becomes a policy-gated, recorded task (D-049)",
    }
    log.info("ai.review_queue", engagement=str(engagement_id), items=len(items))
    return out


async def task_exchanges(session: AsyncSession, session_factory: async_sessionmaker,
                         evidence_root: str, engagement_id: uuid.UUID,
                         task_id: uuid.UUID) -> dict:
    """Captured request/response pairs attributed to one task — the raw
    material for the brain's judgment. Bodies resolve from the evidence store
    and are redacted with the central processors before leaving the engine."""
    from wde.evidence.store import EvidenceStore
    from wde.state.models import ApiEndpoint, ApiObservation

    await _task_for(session, engagement_id, task_id)

    observations = (await session.execute(
        select(ApiObservation, ApiEndpoint)
        .join(ApiEndpoint, ApiObservation.api_endpoint_id == ApiEndpoint.id)
        .where(ApiObservation.task_id == task_id)
        .order_by(ApiObservation.observed_at)
    )).all()

    store = EvidenceStore(evidence_root, session_factory, engagement_id)
    items = []
    for obs, endpoint in observations[:MAX_EXCHANGES]:
        request_body = None
        response_body = None
        if obs.request_body_ref:
            request_body = _redacted_body(await _safe_body(store, obs.request_body_ref))
        if obs.response_body_ref:
            response_body = _redacted_body(await _safe_body(store, obs.response_body_ref))
        items.append({
            "endpoint": f"{endpoint.method} {endpoint.path_template}",
            "response_status": obs.response_status,
            "attribution": obs.attribution,
            "confidence": (float(obs.correlation_confidence)
                           if obs.correlation_confidence is not None else None),
            "classification": obs.classification,
            "observation_count": obs.observation_count,
            "request_headers": redact_mapping(obs.request_headers or {}),
            "response_headers": redact_mapping(obs.response_headers or {}),
            "request_body": request_body,
            "response_body": response_body,
        })

    out = {
        "task_id": str(task_id),
        "engagement_id": str(engagement_id),
        "count": len(items),
        "exchanges": items,
        "capped": len(observations) > len(items),  # no silent truncation
    }
    log.info("ai.task_exchanges", task=str(task_id), exchanges=len(items))
    return out


async def _safe_body(store: EvidenceStore, ref: uuid.UUID) -> bytes | None:
    try:
        return await store.get_by_ref(ref)
    except Exception as exc:  # noqa: BLE001 - missing evidence must not kill the read
        log.warning("ai.evidence_read_failed", ref=str(ref), error=str(exc))
        return None


async def enqueue_ai_task(session: AsyncSession, engagement_id: uuid.UUID, *,
                          element_id: str, op: str,
                          input_value: str | None = None, reason: str) -> dict:
    """The brain's ONLY write path: request a specific, policy-gated, recorded
    task. Creates a DISCOVERED task (dedup-keyed; identical re-requests
    collapse) and lets the CoverageEngine queue it — the AI never transitions
    status itself (TD-011)."""
    from wde.coverage.engine import CoverageEngine
    from wde.exploration.planner import expected_evidence_for
    from wde.exploration.policy import suggest_risk_category
    from wde.state.models import ExplorationTask
    from wde.state.repository import TaskRepository

    if op not in ALLOWED_OPS:
        raise WdeError(f"op '{op}' is not an allowed exploration operation "
                       f"(allowed: {sorted(ALLOWED_OPS)})")
    if not reason or not reason.strip():
        raise WdeError("an explicit reason is required for every AI-requested task (D-049)")
    reason = reason.strip()[:MAX_REASON_LENGTH]

    try:
        element_uuid = uuid.UUID(element_id)
    except ValueError as exc:
        raise WdeError(f"element_id is not a valid UUID: {element_id}") from exc
    element = await _element_for(session, element_uuid)
    if element is None:
        raise WdeError(f"element {element_id} not found")
    observation = (element.selector_candidates or {}).get("observation", {}) or {}

    task_id = await TaskRepository(session).create(
        engagement_id=engagement_id,
        element_id=element.id,
        task_type=op,
        risk_category=suggest_risk_category(op, observation),
        expected_network_evidence=expected_evidence_for(op, observation),
        dedup_key=f"{op}:ai:{element.identity_hash}:{_slug(input_value)}",
    )
    row = await session.get(ExplorationTask, task_id)
    if row is None:  # pragma: no cover - create() just returned the id
        raise WdeError(f"task {task_id} disappeared after creation")
    row.intent = {"source": "ai", "input_value": input_value, "reason": reason}
    await session.flush()

    queued = await CoverageEngine(session, engagement_id).queue_proposals("ai")
    log.info("ai.task_requested", engagement=str(engagement_id), op=op,
             element=element_id, queued=len(queued))
    return {
        "requested": {"task_id": str(task_id), "op": op, "element_id": element_id,
                      "input_value": input_value, "reason": reason},
        "queued": [str(t) for t in queued],
        "note": "executes on the next run/converge round through the PolicyGate "
                "(D-049); the request never bypasses policy or the ledger",
    }
