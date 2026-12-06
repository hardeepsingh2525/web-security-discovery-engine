"""Phase 8 acceptance criteria (plan.md §16 Phase 8).

1. Document observed workflows (§7 business-logic inventory).
2. Identify reachable state transitions.
3. Compare functionality across authorized roles (§8 matrix).
4. Maintain evidence for each relationship.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from tests.conftest import PLAYWRIGHT_AVAILABLE
from wde.business_logic.inventory import build_business_logic_inventory
from wde.orchestrator import Orchestrator
from wde.state.models import (
    ApiObservation,
    InteractiveElement,
    Page,
    Role,
    RoleVisibility,
)

pytestmark = [
    pytest.mark.skipif(not PLAYWRIGHT_AVAILABLE, reason="Playwright browsers not installed"),
    pytest.mark.usefixtures("db_session"),
]


@pytest.fixture
async def two_role_engagement(db_session, session_factory, make_engagement, app_server, monkeypatch):
    monkeypatch.setenv("WDE_TEST_ADMIN_USERNAME", "testuser")
    monkeypatch.setenv("WDE_TEST_ADMIN_PASSWORD", "testpass")
    monkeypatch.setenv("WDE_TEST_MANAGER_USERNAME", "manager")
    monkeypatch.setenv("WDE_TEST_MANAGER_PASSWORD", "managerpass")

    from pathlib import Path

    from wde.engagement.config import load_spec_file

    spec_file = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "configs" / "engagement_valid.yaml"
    spec = load_spec_file(str(spec_file))
    spec.engagement.name = f"p8-{uuid.uuid4().hex[:10]}"
    spec.engagement.target_url = app_server.base_url
    spec.scope.include = [f"{app_server.base_url}/*"]
    for role in spec.roles:
        role.login_url = f"{app_server.base_url}/login"
        role.success_indicator = "text=Resource Workspace"

    # second role: manager account with its own credentials ref
    import copy

    mgr = copy.deepcopy(spec.roles[0])
    mgr.name = "manager"
    mgr.credentials_ref = "WDE_TEST_MANAGER"
    mgr.success_indicator = "text=Resource Workspace"
    spec.roles.append(mgr)

    from wde.engagement.manager import EngagementManager

    record = await EngagementManager(db_session).create_from_spec(spec)
    await db_session.commit()
    return record


async def test_ac1_ac2_workflows_and_transitions_documented(
    db_session, session_factory, two_role_engagement, app_server
) -> None:
    summary = await Orchestrator(session_factory, two_role_engagement.id, max_tasks=250).run()
    assert summary.executed > 0

    inventory = await build_business_logic_inventory(db_session, two_role_engagement.id,
                                                     role_names={})
    # AC1: observed workflows documented — the wizard form workflow exists with steps
    form_workflows = [w for w in inventory["workflows"] if w["type"] == "form"]
    assert form_workflows, "no form workflows documented"
    assert any(len(w["steps"]) >= 2 for w in form_workflows), "multi-stage form steps missing"

    # AC2: reachable state transitions recorded (action-level, observed)
    transitions = [t for w in inventory["workflows"] for t in w["observed_transitions"]]
    assert transitions, "no observed transitions recorded"
    assert any(t["classification"] in {"create", "update", "delete"} for t in transitions)


async def test_ac3_roles_compared_across_authorized_functionality(
    db_session, session_factory, two_role_engagement, app_server
) -> None:
    await Orchestrator(session_factory, two_role_engagement.id, max_tasks=250).run()

    roles = (await db_session.execute(
        select(Role).where(Role.engagement_id == two_role_engagement.id)
    )).scalars().all()
    assert len(roles) == 2

    # the manager-only approve control was discovered under the manager role
    # (scoped to THIS engagement: prior runs may hold identically-named rows)
    from wde.state.models import ApplicationNode

    approve_elements = (await db_session.execute(
        select(InteractiveElement)
        .join(Page, InteractiveElement.page_id == Page.id)
        .join(ApplicationNode, Page.application_node_id == ApplicationNode.id)
        .where(
            ApplicationNode.engagement_id == two_role_engagement.id,
            InteractiveElement.accessible_name.contains("Approve"),
        )
    )).scalars().all()
    assert approve_elements, "manager-only control not discovered"

    # §8 matrix: manager visible; the other role did not observe it
    visibility = (await db_session.execute(
        select(RoleVisibility).where(
            RoleVisibility.element_id.in_([e.id for e in approve_elements]))
    )).scalars().all()
    statuses = {v.visibility_status for v in visibility}
    assert "visible" in statuses
    # not_observed rows exist for the other role(s) — differences recorded
    # without semantic interpretation (§8)
    assert any(v.visibility_status == "not_observed" for v in visibility) or len(roles) == 1


async def test_ac4_relationship_evidence_maintained(
    db_session, session_factory, two_role_engagement, app_server
) -> None:
    await Orchestrator(session_factory, two_role_engagement.id, max_tasks=250).run()

    inventory = await build_business_logic_inventory(db_session, two_role_engagement.id,
                                                     role_names={})
    rels = inventory["relationship_candidates"]
    assert rels, "no relationship candidates from the nested assets API"

    for rel in rels:
        assert rel["basis"] == "url_structure"
        assert rel["evidence_observations"], "relationship lacks evidence observations"

    # every evidence observation resolves to a real row (evidence maintained)
    for rel in rels:
        for obs_id in rel["evidence_observations"]:
            row = await db_session.get(ApiObservation, uuid.UUID(obs_id))
            assert row is not None
            assert row.api_endpoint_id == uuid.UUID(rel["child_endpoint_id"])


async def test_business_logic_export_serializable(
    db_session, session_factory, two_role_engagement, app_server
) -> None:
    import json

    await Orchestrator(session_factory, two_role_engagement.id, max_tasks=250).run()
    inventory = await build_business_logic_inventory(db_session, two_role_engagement.id,
                                                     role_names={})
    serialized = json.dumps(inventory)  # JSON-canonical export must serialize
    assert "workflows" in serialized
