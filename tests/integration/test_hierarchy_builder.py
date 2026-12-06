"""HierarchyBuilder: evidence-derived node tree, find-or-create discipline."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from wde.hierarchy.builder import HierarchyBuilder
from wde.state.models import ApplicationNode, Page

pytestmark = [pytest.mark.usefixtures("db_session")]


async def test_root_and_page_nodes_created_once(db_session, make_engagement) -> None:
    record = await make_engagement()
    builder = HierarchyBuilder(db_session, record.id, record.target_url)

    root1 = await builder.ensure_root()
    root2 = await builder.ensure_root()
    assert root1 == root2

    page_a = await builder.record_page(route="/resources", title="Resources", state_fingerprint="fp-1")
    page_a_again = await builder.record_page(route="/resources", title="Resources", state_fingerprint="fp-1")
    assert page_a == page_a_again  # same route + same state → same page row

    nodes = (await db_session.execute(
        select(ApplicationNode).where(ApplicationNode.engagement_id == record.id)
    )).scalars().all()
    assert len(nodes) == 2  # application root + one page node, no duplicates
    assert {n.node_type for n in nodes} == {"application", "page"}
    assert nodes[0].name in record.target_url or any(n.name == "Resources" for n in nodes)


async def test_new_state_same_route_creates_page_row_not_node(db_session, make_engagement) -> None:
    record = await make_engagement()
    builder = HierarchyBuilder(db_session, record.id, record.target_url)
    page_base = await builder.record_page(route="/resources", title="Resources", state_fingerprint="fp-base")
    page_modal = await builder.record_page(route="/resources", title="Resources", state_fingerprint="fp-modal")

    assert page_base != page_modal  # distinct state → distinct page row
    nodes = (await db_session.execute(
        select(ApplicationNode).where(ApplicationNode.engagement_id == record.id,
                                      ApplicationNode.node_type == "page")
    )).scalars().all()
    assert len(nodes) == 1  # route node shared; states live on the pages table

    pages = (await db_session.execute(
        select(Page).where(Page.application_node_id == nodes[0].id)
    )).scalars().all()
    assert {p.state_fingerprint for p in pages} == {"fp-base", "fp-modal"}


async def test_different_routes_are_distinct_nodes(db_session, make_engagement) -> None:
    record = await make_engagement()
    builder = HierarchyBuilder(db_session, record.id, record.target_url)
    await builder.record_page(route="/resources", title="Resources", state_fingerprint="fp-1")
    await builder.record_page(route="/leave", title="Leave", state_fingerprint="fp-2")

    nodes = (await db_session.execute(
        select(ApplicationNode).where(ApplicationNode.engagement_id == record.id,
                                      ApplicationNode.node_type == "page")
    )).scalars().all()
    assert {n.route for n in nodes} == {"/resources", "/leave"}


async def test_spa_fragment_routes_are_distinct(db_session, make_engagement) -> None:
    record = await make_engagement()
    builder = HierarchyBuilder(db_session, record.id, record.target_url)
    await builder.record_page(route="/#/list", title="List", state_fingerprint="fp-list")
    await builder.record_page(route="/#/detail", title="Detail", state_fingerprint="fp-detail")
    nodes = (await db_session.execute(
        select(ApplicationNode).where(ApplicationNode.engagement_id == record.id,
                                      ApplicationNode.node_type == "page")
    )).scalars().all()
    assert len(nodes) == 2
