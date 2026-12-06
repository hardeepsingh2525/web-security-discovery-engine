"""Endpoint and observation persistence (plan.md §6.4/§6.5, D-023).

- `upsert_endpoint` — get-or-create by the ``(engagement, host, method,
  path_template)`` unique constraint; ``endpoint_path`` records the last raw
  representative, ``first_seen_at``/``last_seen_at`` track activity.
- `record_observation` — variant-preserving: the unique constraint
  ``(endpoint, role, request_body_hash)`` collapses identical re-executions by
  incrementing ``observation_count`` while **distinct variants are preserved
  as separate rows** (never overwritten — §6.4).
- `build_inventory` — §6.5 JSON inventory: everything observed, nothing
  inferred; examples resolved from the evidence store by reference.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from wde.correlation.correlator import CorrelationResult
from wde.errors import DatabaseError
from wde.logging_setup import get_logger
from wde.state.models import ApiEndpoint, ApiObservation

log = get_logger(__name__)


async def upsert_endpoint(
    session: AsyncSession, *, engagement_id: uuid.UUID, host: str, method: str,
    endpoint_path: str, path_template: str, content_type: str = "",
) -> uuid.UUID:
    result = await session.execute(
        select(ApiEndpoint).where(
            ApiEndpoint.engagement_id == engagement_id,
            ApiEndpoint.host == host,
            ApiEndpoint.method == method,
            ApiEndpoint.path_template == path_template,
        )
    )
    row = result.scalar_one_or_none()
    if row is not None:
        row.last_seen_at = datetime.now(UTC)
        row.endpoint_path = endpoint_path or row.endpoint_path
        if content_type:
            row.content_type = content_type
        await session.flush()
        return row.id
    try:
        row = ApiEndpoint(
            engagement_id=engagement_id,
            host=host,
            method=method,
            endpoint_path=endpoint_path,
            path_template=path_template,
            content_type=content_type,
        )
        session.add(row)
        await session.flush()
        return row.id
    except IntegrityError:
        await session.rollback()
        result = await session.execute(
            select(ApiEndpoint).where(
                ApiEndpoint.engagement_id == engagement_id,
                ApiEndpoint.host == host,
                ApiEndpoint.method == method,
                ApiEndpoint.path_template == path_template,
            )
        )
        row = result.scalar_one_or_none()
        if row is None:
            raise DatabaseError("endpoint upsert raced and no row appeared") from None
        return row.id


async def record_observation(
    session: AsyncSession, *, endpoint_id: uuid.UUID, result: CorrelationResult,
    request_headers: dict, request_body_ref: uuid.UUID | None,
    request_body_hash: str | None, response_headers: dict,
    response_body_ref: uuid.UUID | None, role_id: uuid.UUID | None,
) -> tuple[uuid.UUID, bool]:
    """Persist one correlated observation; variant-preserving (D-023)."""
    existing = None
    if role_id is not None and request_body_hash is not None:
        found = await session.execute(
            select(ApiObservation).where(
                ApiObservation.api_endpoint_id == endpoint_id,
                ApiObservation.role_id == role_id,
                ApiObservation.request_body_hash == request_body_hash,
            )
        )
        existing = found.scalar_one_or_none()
    if existing is not None:
        existing.observation_count += 1
        await session.flush()
        return existing.id, False

    row = ApiObservation(
        api_endpoint_id=endpoint_id,
        task_id=result.task_id,
        role_id=role_id,
        recording_id=result.exchange_id,
        request_headers=request_headers,
        request_body_ref=request_body_ref,
        request_body_hash=request_body_hash,
        response_status=result.response_status,
        response_headers=response_headers,
        response_body_ref=response_body_ref,
        correlation_confidence=_decimal(result.confidence),
        attribution=result.attribution,
        classification="first_party",
        redaction_status="redacted",
    )
    session.add(row)
    await session.flush()
    return row.id, True


def _decimal(confidence: float):
    from decimal import Decimal

    return Decimal(str(round(confidence, 3)))


async def build_inventory(session: AsyncSession, engagement_id: uuid.UUID) -> dict:
    """§6.5 API inventory: observed facts only, no inferred schema."""
    from wde.state.models import ApiEndpoint, ApiObservation

    endpoints = (await session.execute(
        select(ApiEndpoint).where(ApiEndpoint.engagement_id == engagement_id)
        .order_by(ApiEndpoint.host, ApiEndpoint.path_template, ApiEndpoint.method)
    )).scalars().all()

    from typing import Any as _Any

    inventory: dict[str, _Any] = {"engagement_id": str(engagement_id), "endpoints": []}
    for endpoint in endpoints:
        observations = (await session.execute(
            select(ApiObservation).where(ApiObservation.api_endpoint_id == endpoint.id)
        )).scalars().all()
        inventory["endpoints"].append({
            "endpoint": f"{endpoint.method} {endpoint.host}{endpoint.path_template}",
            "host": endpoint.host,
            "method": endpoint.method,
            "endpoint_path_raw": endpoint.endpoint_path,
            "path_template": endpoint.path_template,
            "content_type": endpoint.content_type,
            "first_seen_at": endpoint.first_seen_at.isoformat(),
            "last_seen_at": endpoint.last_seen_at.isoformat(),
            "observations": [{
                "id": str(o.id),
                "task_id": str(o.task_id) if o.task_id else None,
                "role_id": str(o.role_id) if o.role_id else None,
                "recording_id": str(o.recording_id) if o.recording_id else None,
                "request_body_ref": str(o.request_body_ref) if o.request_body_ref else None,
                "request_body_hash": o.request_body_hash,
                "response_status": o.response_status,
                "response_body_ref": str(o.response_body_ref) if o.response_body_ref else None,
                "correlation_confidence": float(o.correlation_confidence or 0),
                "attribution": o.attribution,
                "observation_count": o.observation_count,
                "observed_at": o.observed_at.isoformat(),
            } for o in observations],
            "observed_status_codes": sorted({o.response_status for o in observations
                                             if o.response_status is not None}),
            "roles_observed": sorted({str(o.role_id) for o in observations if o.role_id}),
        })
    inventory["total_endpoints"] = len(inventory["endpoints"])
    inventory["total_observations"] = sum(len(e["observations"]) for e in inventory["endpoints"])
    log.info("inventory.built", endpoints=inventory["total_endpoints"],
             observations=inventory["total_observations"])
    return inventory
