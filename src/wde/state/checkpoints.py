"""Checkpoint infrastructure facade (plan.md I5, architecture §11).

The orchestrator calls ``checkpoint()`` after every task transition and
control-state change; ``resume_context()`` returns the latest checkpoint for
the resume algorithm.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from wde.state.repository import CheckpointRepository


@dataclass(frozen=True)
class ResumeContext:
    checkpoint_id: uuid.UUID
    current_task_id: uuid.UUID | None
    workflow_state: dict
    browser_state_ref: uuid.UUID | None


class CheckpointManager:
    def __init__(self, session: AsyncSession, engagement_id: uuid.UUID) -> None:
        self._repo = CheckpointRepository(session)
        self._engagement_id = engagement_id

    async def checkpoint(
        self,
        *,
        role_id: uuid.UUID | None = None,
        current_task_id: uuid.UUID | None = None,
        workflow_state: dict | None = None,
        browser_state_ref: uuid.UUID | None = None,
        navigation_path_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        return await self._repo.save(
            engagement_id=self._engagement_id,
            role_id=role_id,
            browser_state_ref=browser_state_ref,
            current_task_id=current_task_id,
            workflow_state=workflow_state,
            navigation_path_id=navigation_path_id,
        )

    async def resume_context(self) -> ResumeContext | None:
        row = await self._repo.latest(self._engagement_id)
        if row is None:
            return None
        return ResumeContext(
            checkpoint_id=row.id,
            current_task_id=row.current_task_id,
            workflow_state=row.workflow_state,
            browser_state_ref=row.browser_state_ref,
        )
