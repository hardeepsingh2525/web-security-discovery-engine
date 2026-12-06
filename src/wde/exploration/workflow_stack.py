"""Workflow stack (plan.md F3): nested exploration frames with persistence.

A frame is pushed when exploration enters a contained surface (modal, tab
panel, opened dropdown) and popped when it is closed. Frames persist as rows
in the ``workflows`` table with per-action ``workflow_steps`` — the F5
multi-stage state foundation, kept minimal in Phase 4.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from wde.logging_setup import get_logger
from wde.state.models import Workflow, WorkflowStep

log = get_logger(__name__)


@dataclass
class WorkflowFrame:
    workflow_id: uuid.UUID
    name: str
    kind: str  # modal | tab | dropdown | page
    depth: int
    steps: int = 0


class WorkflowStack:
    def __init__(self, session: AsyncSession, engagement_id: uuid.UUID, role_id: uuid.UUID) -> None:
        self._session = session
        self._engagement_id = engagement_id
        self._role_id = role_id
        self._frames: list[WorkflowFrame] = []

    @property
    def frames(self) -> list[WorkflowFrame]:
        return list(self._frames)

    @property
    def depth(self) -> int:
        return len(self._frames)

    def current(self) -> WorkflowFrame | None:
        return self._frames[-1] if self._frames else None

    async def push(self, *, name: str, kind: str, parent_workflow_id: uuid.UUID | None = None) -> WorkflowFrame:
        parent = self.current()
        row = Workflow(
            engagement_id=self._engagement_id,
            parent_workflow_id=parent_workflow_id or (parent.workflow_id if parent else None),
            role_id=self._role_id,
            name=name,
            workflow_type=kind,
        )
        self._session.add(row)
        await self._session.flush()
        frame = WorkflowFrame(workflow_id=row.id, name=name, kind=kind, depth=len(self._frames))
        self._frames.append(frame)
        log.info("workflow.pushed", name=name, kind=kind, depth=frame.depth)
        return frame

    async def pop(self) -> WorkflowFrame | None:
        frame = self._frames.pop() if self._frames else None
        if frame is not None:
            row = await self._session.get(Workflow, frame.workflow_id)
            if row is not None:
                row.workflow_status = "closed"
                await self._session.flush()
            log.info("workflow.popped", name=frame.name, depth=self.depth)
        return frame

    async def record_step(self, *, name: str, page_id: uuid.UUID | None, capture: dict | None = None) -> int | None:
        """Record one action step on the current frame (if any)."""
        frame = self.current()
        if frame is None:
            return None
        row = WorkflowStep(
            workflow_id=frame.workflow_id,
            step_index=frame.steps,
            name=name,
            page_id=page_id,
            entered_via={"depth": frame.depth},
            capture=capture or {},
        )
        self._session.add(row)
        frame.steps += 1
        await self._session.flush()
        return frame.steps
