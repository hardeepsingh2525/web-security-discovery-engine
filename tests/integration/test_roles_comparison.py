"""Role comparison matrix (plan.md §8, RF-1)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from wde.roles.comparison import compare_role_sets, persist_role_visibility

pytestmark = [pytest.mark.usefixtures("db_session")]


def _obs(tag="button", text="X"):
    return {"tag": tag, "text": text}


def test_comparison_matrix_rows() -> None:
    role_sets = {
        "manager": {"h-approve": _obs(text="Approve record"),
                    "h-view": _obs(text="View resources")},
        "employee": {"h-view": _obs(text="View resources")},
    }
    rows = compare_role_sets(role_sets)
    assert len(rows) == 2  # union of identities
    approve = next(r for r in rows if r.observation["text"] == "Approve record")
    assert approve.visibility == {"manager": "visible", "employee": "not_observed"}
    assert approve.differentiated
    view = next(r for r in rows if r.observation["text"] == "View resources")
    assert view.visibility == {"manager": "visible", "employee": "visible"}
    assert not view.differentiated


async def test_persist_role_visibility_rows(db_session, make_engagement) -> None:
    from wde.state.models import Role, RoleVisibility

    record = await make_engagement()
    await db_session.commit()
    roles = (await db_session.execute(
        select(Role).where(Role.engagement_id == record.id)
    )).scalars().all()
    second = Role(engagement_id=record.id, role_name="manager", credentials_ref="X",
                  login_url="http://x/login", selectors={}, success_indicator="")
    db_session.add(second)
    await db_session.flush()

    from wde.hierarchy.builder import HierarchyBuilder

    page_id = await HierarchyBuilder(
        db_session, record.id, record.target_url).record_page(
        route="/", title="t", state_fingerprint="rv-fp")

    # element rows: manager observed the approve control; employee did not
    from wde.discovery.registry import ElementRegistry

    registry = ElementRegistry(db_session)
    from wde.discovery.reconcile import DiscoveredElement
    from wde.identity.schemes import fingerprint

    def _el(obs):
        return DiscoveredElement(observation=obs, identity_hash=fingerprint(obs, "struct-ctx"),
                                 sources={"dom"})

    mgr_element = _el({"tag": "button", "type": "button", "role": "", "ariaLabel": "",
                       "nameAttr": "", "placeholder": "", "title": "", "text": "Approve record",
                       "value": "", "ancestorContext": [{"tag": "section", "role": "region",
                                                         "ariaLabel": "Manager controls", "rowId": ""}],
                       "nearestHeading": "Manager controls", "dialogContext": "", "rowText": ""})
    mgr_result = await registry.persist(page_id=page_id, role_id=second.id,
                                        elements=[mgr_element])
    await db_session.commit()

    role_sets = {
        "manager": {mgr_element.identity_hash: mgr_element.observation},
        # employee/admin: ledger query returns nothing for this identity
        roles[0].role_name: {},
    }
    element_rows_by_role = {second.id: mgr_result.element_rows}
    comparisons = compare_role_sets(role_sets)

    persisted = await persist_role_visibility(
        db_session, engagement_id=record.id,
        element_rows_by_role=element_rows_by_role,
        comparisons=comparisons,
        role_ids_by_name={"manager": second.id, roles[0].role_name: roles[0].id},
    )
    await db_session.commit()
    assert persisted >= 1

    rows = (await db_session.execute(
        select(RoleVisibility).where(RoleVisibility.engagement_id == record.id)
    )).scalars().all()
    assert rows
    assert rows[0].visibility_status == "visible"
