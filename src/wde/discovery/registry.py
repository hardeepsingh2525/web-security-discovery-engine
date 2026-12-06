"""ElementRegistry (C6 + Module I ledger): persistent element inventory.

Upserts reconciled elements against the ``(page_id, role_id, identity_hash)``
uniqueness constraint (RF-1, D-023):

- known element, same structure → row identity preserved, sources merged,
  ``last_seen_at`` refreshed;
- same identity but a **structurally different observation** (hash collision,
  KI-004) → recorded as an UNCERTAIN disposition and *not* merged — the
  existing row wins and the collision is counted and logged;
- new element → inserted; a race that trips the unique constraint is resolved
  by re-select, never by silent duplication.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from wde.discovery.reconcile import DiscoveredElement, element_key
from wde.errors import DatabaseError
from wde.logging_setup import get_logger
from wde.state.models import InteractiveElement

log = get_logger(__name__)


@dataclass
class RegistryResult:
    created: int = 0
    known: int = 0
    collisions: int = 0
    element_rows: dict[str, uuid.UUID] = field(default_factory=dict)  # identity_hash -> row id
    uncertain_hashes: list[str] = field(default_factory=list)


class ElementRegistry:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def persist(
        self, *, page_id: uuid.UUID, role_id: uuid.UUID, elements: list[DiscoveredElement],
        prerequisite: dict | None = None,
    ) -> RegistryResult:
        result = RegistryResult()
        for element in elements:
            existing = await self._find(page_id, role_id, element.identity_hash)
            if existing is not None:
                if element_key(element.observation) != (existing.selector_candidates or {}).get("element_key"):
                    # identity collision: refuse to merge, surface as uncertain (KI-004)
                    result.collisions += 1
                    result.uncertain_hashes.append(element.identity_hash)
                    result.element_rows.setdefault(element.identity_hash, existing.id)
                    log.warning("discovery.identity_collision", identity=element.identity_hash,
                                disposition="uncertain")
                    continue
                await self._touch(existing, element)
                result.known += 1
                result.element_rows[element.identity_hash] = existing.id
                continue
            try:
                row_id = await self._insert(page_id, role_id, element, prerequisite=prerequisite)
                result.created += 1
                result.element_rows[element.identity_hash] = row_id
            except IntegrityError as exc:
                # concurrent insert of the same identity: the winner is authoritative
                await self._session.rollback()
                existing = await self._find(page_id, role_id, element.identity_hash)
                if existing is None:
                    raise DatabaseError(
                        "Element insert raced and no row appeared",
                        details={"identity": element.identity_hash},
                    ) from exc
                result.known += 1
                result.element_rows[element.identity_hash] = existing.id
        log.info("discovery.registry", created=result.created, known=result.known,
                 collisions=result.collisions)
        return result

    async def _find(
        self, page_id: uuid.UUID, role_id: uuid.UUID, identity_hash: str
    ) -> InteractiveElement | None:
        result = await self._session.execute(
            select(InteractiveElement).where(
                InteractiveElement.page_id == page_id,
                InteractiveElement.role_id == role_id,
                InteractiveElement.identity_hash == identity_hash,
            )
        )
        return result.scalar_one_or_none()

    async def _touch(self, row: InteractiveElement, element: DiscoveredElement) -> None:
        merged = sorted(set(row.discovery_sources or []) | set(element.sources))
        row.discovery_sources = merged
        row.last_seen_at = datetime.now(UTC)
        await self._session.flush()

    async def _insert(
        self, page_id: uuid.UUID, role_id: uuid.UUID, element: DiscoveredElement,
        *, prerequisite: dict | None = None,
    ) -> uuid.UUID:
        obs = element.observation
        row = InteractiveElement(
            page_id=page_id,
            role_id=role_id,
            element_type=obs.get("tag", "unknown"),
            accessible_name=obs.get("ariaLabel") or obs.get("text", "") or obs.get("computedName", ""),
            selector_candidates={
                "element_key": element_key(obs),
                "tag": obs.get("tag"),
                "aria_label": obs.get("ariaLabel"),
                "name_attr": obs.get("nameAttr"),
                "text": obs.get("text", "")[:80],
                "observation": obs,
                **({"prerequisite": prerequisite} if prerequisite else {}),
            },
            dom_fingerprint="",
            identity_hash=element.identity_hash,
            visual_coords=obs.get("rect"),
            discovery_sources=sorted(element.sources),
            interaction_status="not_interacted",
        )
        self._session.add(row)
        await self._session.flush()
        return row.id
