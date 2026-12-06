"""Role comparison (plan.md §8, RF-1): the §8 functionality matrix.

Per-role element ledgers are matched **by identity_hash** — the struct-ctx
fingerprint is deliberately role-independent (its inputs exclude anything
role-specific), so equal hashes mean "the same control" across roles and
unequal sets mean role-differentiated UI.

Honesty rules (§8): a control absent from a role's ledger is recorded as
``not_observed`` — never as "unauthorized" or "vulnerable" (plan.md §8:
differences must not be semantically interpreted). The canonical element row
(the first role that observed it) anchors ``role_visibility`` rows so every
matrix entry carries evidence.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from wde.logging_setup import get_logger
from wde.state.models import InteractiveElement, RoleVisibility

log = get_logger(__name__)

VISIBILITY_VISIBLE = "visible"
VISIBILITY_NOT_OBSERVED = "not_observed"


@dataclass
class ComparisonRow:
    identity_hash: str
    observation: dict
    visibility: dict[str, str] = field(default_factory=dict)  # role_name → status

    @property
    def differentiated(self) -> bool:
        return len(set(self.visibility.values())) > 1


def compare_role_sets(role_sets: dict[str, dict[str, dict]]) -> list[ComparisonRow]:
    """Compare per-role element ledgers: ``role_sets[role_name][identity] = observation``.

    Returns one row per identity in the union, with per-role visibility status.
    """
    all_identities: dict[str, dict] = {}
    for role_set in role_sets.values():
        for identity, observation in role_set.items():
            all_identities.setdefault(identity, observation)

    rows: list[ComparisonRow] = []
    for identity, observation in sorted(all_identities.items(), key=lambda kv: _sort_key(kv[1])):
        visibility = {
            role: (VISIBILITY_VISIBLE if identity in role_set else VISIBILITY_NOT_OBSERVED)
            for role, role_set in role_sets.items()
        }
        rows.append(ComparisonRow(identity_hash=identity, observation=observation, visibility=visibility))
    return rows


def _sort_key(observation: dict) -> tuple:
    return (observation.get("tag", ""), observation.get("text", "")[:60],
            observation.get("ariaLabel", ""))


async def persist_role_visibility(
    session: AsyncSession, *, engagement_id: uuid.UUID,
    element_rows_by_role: dict[uuid.UUID, dict[str, uuid.UUID]],
    comparisons: list[ComparisonRow], role_ids_by_name: dict[str, uuid.UUID],
) -> int:
    """Persist the §8 comparison matrix to ``role_visibility``.

    ``element_rows_by_role`` maps role_id → {identity_hash → element row id}
    (the registry result per role). The canonical element row is the first
    role's row for the identity; roles that never observed the control point
    at the canonical row with ``not_observed`` — the evidence reference is the
    canonical element itself.
    """
    persisted = 0
    for row in comparisons:
        canonical_element_id = None
        canonical_page_id = None
        for _role_id, identity_map in element_rows_by_role.items():
            if row.identity_hash in identity_map:
                canonical_element_id = identity_map[row.identity_hash]
                break
        if canonical_element_id is None:
            continue  # no evidence row anywhere: skip rather than invent
        element_row = await session.get(InteractiveElement, canonical_element_id)
        if element_row is None:
            continue
        canonical_page_id = element_row.page_id
        for role_name, status in row.visibility.items():
            role_id = role_ids_by_name.get(role_name)
            if role_id is None:
                continue  # role unknown to the engagement: skip, never invent
            existing = await _exists(session, role_id, canonical_page_id, canonical_element_id)
            if existing:
                continue
            session.add(RoleVisibility(
                engagement_id=engagement_id,
                role_id=role_id,
                page_id=canonical_page_id,
                element_id=canonical_element_id,
                visibility_status=status,
                evidence_reference=None,
            ))
            persisted += 1
    await session.flush()
    log.info("roles.comparison_persisted", rows=persisted)
    return persisted


async def _exists(session: AsyncSession, role_id: uuid.UUID, page_id: uuid.UUID,
                  element_id: uuid.UUID) -> bool:
    from sqlalchemy import select

    from wde.state.models import RoleVisibility

    result = await session.execute(
        select(RoleVisibility.id).where(
            RoleVisibility.role_id == role_id,
            RoleVisibility.page_id == page_id,
            RoleVisibility.element_id == element_id,
        )
    )
    return result.scalar_one_or_none() is not None
