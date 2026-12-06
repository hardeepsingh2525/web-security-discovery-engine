"""Engagement lifecycle (architecture §5.1).

Refuses to create or run an engagement without an authorization acknowledgment
(G10) and stores the compiled configuration snapshot as the as-run record.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from wde.engagement.config import (
    EngagementSpec,
    compiled_snapshot,
    load_spec_file,
)
from wde.errors import AuthorizationError, ConfigError
from wde.logging_setup import get_logger
from wde.state.repository import EngagementRecord, EngagementRepository

log = get_logger(__name__)


class EngagementManager:
    def __init__(self, session: AsyncSession) -> None:
        self._repo = EngagementRepository(session)

    async def create_from_file(self, path: str) -> EngagementRecord:
        spec = load_spec_file(path)
        return await self.create_from_spec(spec)

    async def create_from_spec(self, spec: EngagementSpec) -> EngagementRecord:
        _validate_spec(spec)
        engagement_id = await self._repo.create(
            name=spec.engagement.name,
            target_url=spec.engagement.target_url,
            environment=spec.engagement.environment,
            execution_profile=spec.execution.profile,
            external_side_effects=spec.execution.external_side_effects,
            configuration=compiled_snapshot(spec),
            authorization_ack=spec.engagement.authorization.model_dump(),
            budget_cap_usd=spec.ai.budget_cap_usd,
        )
        for role in spec.roles:
            await self._repo.add_role(
                engagement_id,
                role_name=role.name,
                credentials_ref=role.credentials_ref,
                login_url=role.login_url,
                selectors=role.selectors.model_dump(),
                success_indicator=role.success_indicator,
            )
        record = await self._repo.get(engagement_id)
        log.info("engagement.created", engagement_id=str(engagement_id), name=record.name,
                 profile=record.execution_profile, roles=len(spec.roles))
        return record

    async def get(self, engagement_id: uuid.UUID) -> EngagementRecord:
        return await self._repo.get(engagement_id)

    async def list_all(self) -> list[EngagementRecord]:
        return await self._repo.list_all()

    async def set_control_state(self, engagement_id: uuid.UUID, control_state: str) -> None:
        await self._repo.set_control_state(engagement_id, control_state)

    async def set_status(self, engagement_id: uuid.UUID, status: str) -> None:
        await self._repo.set_status(engagement_id, status)


def _validate_spec(spec: EngagementSpec) -> None:
    ack = spec.engagement.authorization
    if not ack.acknowledged_by:
        raise AuthorizationError(
            f"Engagement '{spec.engagement.name}' has no authorization acknowledgment; refusing to create"
        )
    if not spec.scope.include and not spec.scope.exclude:
        raise ConfigError(
            f"Engagement '{spec.engagement.name}' defines no scope rules (include/exclude); "
            "refusing to create without an explicit scope"
        )
