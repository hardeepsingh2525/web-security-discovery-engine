"""Business logic inventory (plan.md §7): workflow map, transitions, URL-shape
relationship candidates."""

from __future__ import annotations

import pytest

from wde.business_logic.inventory import build_business_logic_inventory
from wde.state.models import ApiEndpoint, ApiObservation, Workflow, WorkflowStep

pytestmark = [pytest.mark.usefixtures("db_session")]


async def test_workflow_map_and_transitions(db_session, make_engagement) -> None:
    record = await make_engagement()
    wf = Workflow(engagement_id=record.id, name="form:be59", workflow_type="form",
                  workflow_status="closed")
    db_session.add(wf)
    await db_session.flush()
    db_session.add(WorkflowStep(
        workflow_id=wf.id, step_index=0, name="stage 1",
        capture={"fields": [{"name": "wiz_name"}]},
    ))
    db_session.add(WorkflowStep(
        workflow_id=wf.id, step_index=1, name="click:Submit wizard",
        capture={"classification": "create", "network_captured": True},
    ))
    await db_session.flush()

    inventory = await build_business_logic_inventory(db_session, record.id,
                                                     role_names={})
    wf_entry = next(w for w in inventory["workflows"] if w["workflow_id"] == str(wf.id))
    assert len(wf_entry["steps"]) == 2
    assert wf_entry["observed_transitions"] == [{
        "step": 1, "action": "click:Submit wizard",
        "classification": "create", "network_captured": True,
    }]
    assert inventory["workflow_count"] == 1
    assert inventory["observed_transitions"] == 1


async def test_relationship_candidates_from_nested_url_shape(db_session, make_engagement) -> None:
    """Parent→child candidate: POST /api/v2/resource/{id}/assets nests under
    /api/v2/resource/{id} (URL-structure basis, evidence observations linked)."""
    record = await make_engagement()
    parent = ApiEndpoint(
        engagement_id=record.id, host="app.example", method="GET",
        endpoint_path="/api/v2/resource/123", path_template="/api/v2/resource/{id}",
    )
    child = ApiEndpoint(
        engagement_id=record.id, host="app.example", method="POST",
        endpoint_path="/api/v2/resource/123/assets",
        path_template="/api/v2/resource/{id}/assets",
    )
    db_session.add_all([parent, child])
    await db_session.flush()
    obs = ApiObservation(
        api_endpoint_id=child.id, response_status=201, attribution="action",
        classification="create", correlation_confidence=0.9,
    )
    db_session.add(obs)
    await db_session.flush()

    inventory = await build_business_logic_inventory(db_session, record.id, role_names={})
    rels = inventory["relationship_candidates"]
    assert len(rels) == 1
    assert rels[0]["parent_endpoint"] == "GET /api/v2/resource/{id}"
    assert rels[0]["child_collection"] == "assets"
    assert rels[0]["basis"] == "url_structure"
    assert str(obs.id) in rels[0]["evidence_observations"]  # evidence per relationship


async def test_no_relationship_without_parameterized_parent(db_session, make_engagement) -> None:
    record = await make_engagement()
    sibling = ApiEndpoint(
        engagement_id=record.id, host="app.example", method="GET",
        endpoint_path="/api/v2/resources", path_template="/api/v2/resources",
    )
    child = ApiEndpoint(
        engagement_id=record.id, host="app.example", method="POST",
        endpoint_path="/api/v2/resources/archive",
        path_template="/api/v2/resources/archive",
    )
    db_session.add_all([sibling, child])
    await db_session.flush()

    inventory = await build_business_logic_inventory(db_session, record.id, role_names={})
    assert inventory["relationship_candidates"] == []  # never invent relations
