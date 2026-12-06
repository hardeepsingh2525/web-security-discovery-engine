"""Business logic inventory (plan.md §7): observed workflow map, action-level
state transitions, and URL-structure relationship candidates.

Honesty boundaries (§7, plan.md: "Do not automatically label an observed
workflow as a vulnerability"; §6.5 "never invent"):
- **Transitions are action-level.** The engine records what it observed —
  action classifications (create/update/delete/...) on workflow steps. Business
  state names ("Demand → Created → Hold") are NOT inferred: the map reports
  observed actions per workflow with their API evidence.
- **Relationships are URL-structure candidates.** A POST whose template nests
  under another endpoint's template (``/api/v2/resource/{id}/assets`` under
  ``/api/v2/resource/{id}``) is a *candidate* parent→child relation, recorded
  with its evidence observations. Semantic parent/child meaning is not claimed.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from wde.logging_setup import get_logger
from wde.state.models import (
    ApiEndpoint,
    ApiObservation,
    Workflow,
    WorkflowStep,
)

log = get_logger(__name__)


async def build_business_logic_inventory(
    session: AsyncSession, engagement_id: uuid.UUID,
    role_names: dict[uuid.UUID, str] | None = None,
) -> dict:
    """Assemble the §7 business-logic inventory from observed evidence."""
    role_names = role_names or {}

    workflows = (await session.execute(
        select(Workflow).where(Workflow.engagement_id == engagement_id)
        .order_by(Workflow.created_at)
    )).scalars().all()

    workflow_map = []
    for workflow in workflows:
        steps = (await session.execute(
            select(WorkflowStep).where(WorkflowStep.workflow_id == workflow.id)
            .order_by(WorkflowStep.step_index)
        )).scalars().all()
        transitions = [{
            "step": step.step_index,
            "action": step.name,
            "classification": (step.capture or {}).get("classification"),
            "network_captured": (step.capture or {}).get("network_captured"),
        } for step in steps if (step.capture or {}).get("classification")]
        workflow_map.append({
            "workflow_id": str(workflow.id),
            "name": workflow.name,
            "type": workflow.workflow_type,
            "status": workflow.workflow_status,
            "role": role_names.get(workflow.role_id) if workflow.role_id else None,
            "parent_workflow_id": str(workflow.parent_workflow_id) if workflow.parent_workflow_id else None,
            "steps": [{
                "index": step.step_index,
                "name": step.name,
                "capture": step.capture or {},
            } for step in steps],
            "observed_transitions": transitions,
        })

    relationships = await _relationship_candidates(session, engagement_id)

    from typing import Any as _Any

    transition_count = sum(
        len(w.get("observed_transitions") or []) for w in workflow_map
        if isinstance(w.get("observed_transitions"), list)
    )
    inventory: dict[str, _Any] = {
        "engagement_id": str(engagement_id),
        "workflows": workflow_map,
        "workflow_count": len(workflow_map),
        "observed_transitions": transition_count,
        "relationship_candidates": relationships,
    }
    log.info("business_logic.built", workflows=inventory["workflow_count"],
             transitions=inventory["observed_transitions"],
             relationships=len(relationships))
    return inventory


async def _relationship_candidates(session: AsyncSession, engagement_id: uuid.UUID) -> list[dict]:
    """URL-structure parent→child candidates: a POST endpoint whose template
    nests under another endpoint's template (§7 relationships, observed-URL
    shape only)."""
    endpoints = (await session.execute(
        select(ApiEndpoint).where(ApiEndpoint.engagement_id == engagement_id)
    )).scalars().all()
    by_template = {e.path_template: e for e in endpoints}

    candidates: list[dict] = []
    for child in endpoints:
        if child.method != "POST":
            continue
        template = child.path_template
        if template.count("{") < 1 or "/" not in template.rstrip("/").rsplit("/", 1)[-2:]:  # noqa: PLR2004
            pass  # structural nesting check below is authoritative
        parent_template = template.rsplit("/", 1)[0]
        parent = by_template.get(parent_template)
        if parent is None or parent.id == child.id:
            continue
        if "{id}" not in parent_template and "{" not in parent_template:
            continue  # parent must be parameterized for a child relation
        child_observations = (await session.execute(
            select(ApiObservation).where(ApiObservation.api_endpoint_id == child.id)
        )).scalars().all()
        candidates.append({
            "parent_endpoint": f"{parent.method} {parent.path_template}",
            "parent_endpoint_id": str(parent.id),
            "child_endpoint": f"{child.method} {child.path_template}",
            "child_endpoint_id": str(child.id),
            "child_collection": child.path_template.rsplit("/", 1)[-1],
            "evidence_observations": [str(o.id) for o in child_observations[:10]],
            "basis": "url_structure",
        })
    return candidates
