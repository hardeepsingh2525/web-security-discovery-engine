"""HierarchyBuilder (Module D, Phase 2 slice).

Builds the evidence-derived node tree: an application root named by the target
host, and one page node per discovered route. Nodes are find-or-create against
the ``uq_application_nodes_identity`` functional unique index; pages are
find-or-create against ``(application_node_id, state_fingerprint)``. Nothing
is invented: a node exists only because a route was actually visited.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from wde.errors import DatabaseError
from wde.logging_setup import get_logger
from wde.state.models import ApplicationNode, Page

log = get_logger(__name__)


class HierarchyBuilder:
    def __init__(self, session: AsyncSession, engagement_id: uuid.UUID, target_url: str) -> None:
        self._session = session
        self._engagement_id = engagement_id
        self._target_host = urlsplit(target_url).netloc or target_url
        self._root_id: uuid.UUID | None = None

    async def ensure_root(self) -> uuid.UUID:
        if self._root_id is not None:
            return self._root_id
        result = await self._session.execute(
            select(ApplicationNode).where(
                ApplicationNode.engagement_id == self._engagement_id,
                ApplicationNode.parent_id.is_(None),
                ApplicationNode.node_type == "application",
            )
        )
        node = result.scalar_one_or_none()
        if node is None:
            try:
                node = ApplicationNode(
                    engagement_id=self._engagement_id,
                    parent_id=None,
                    node_type="application",
                    name=self._target_host,
                    route=None,
                    description="",
                )
                self._session.add(node)
                await self._session.flush()
            except IntegrityError:
                await self._session.rollback()
                result = await self._session.execute(
                    select(ApplicationNode).where(
                        ApplicationNode.engagement_id == self._engagement_id,
                        ApplicationNode.parent_id.is_(None),
                        ApplicationNode.node_type == "application",
                    )
                )
                node = result.scalar_one()
        self._root_id = node.id
        return node.id

    async def record_page(
        self,
        *,
        route: str,
        title: str,
        state_fingerprint: str,
        scroll_status: str | None = None,
    ) -> uuid.UUID:
        """Find-or-create the page node + page row for a visited state."""
        root_id = await self.ensure_root()
        node = await self._find_page_node(root_id, route)
        if node is None:
            try:
                node = ApplicationNode(
                    engagement_id=self._engagement_id,
                    parent_id=root_id,
                    node_type="page",
                    name=title or route,
                    route=route,
                )
                self._session.add(node)
                await self._session.flush()
            except IntegrityError:
                await self._session.rollback()
                node = await self._find_page_node(root_id, route)
                if node is None:
                    raise DatabaseError("Page node uniqueness race could not be resolved") from None

        result = await self._session.execute(
            select(Page).where(
                Page.application_node_id == node.id,
                Page.state_fingerprint == state_fingerprint,
            )
        )
        page = result.scalar_one_or_none()
        if page is None:
            page = Page(
                application_node_id=node.id,
                route=route,
                page_title=title,
                state_fingerprint=state_fingerprint,
                scroll_status=scroll_status or "not_scrolled",
            )
            self._session.add(page)
            await self._session.flush()
        else:
            page.last_seen_at = datetime.now(UTC)
            page.page_title = title or page.page_title
            if scroll_status is not None:
                page.scroll_status = scroll_status
            await self._session.flush()
        log.info("hierarchy.page_recorded", node=str(node.id), page=str(page.id), route=route)
        return page.id

    async def _find_page_node(self, root_id: uuid.UUID, route: str) -> ApplicationNode | None:
        result = await self._session.execute(
            select(ApplicationNode).where(
                ApplicationNode.engagement_id == self._engagement_id,
                ApplicationNode.parent_id == root_id,
                ApplicationNode.node_type == "page",
                ApplicationNode.route == route,
            )
        )
        return result.scalar_one_or_none()
