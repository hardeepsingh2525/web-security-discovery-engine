"""Repositories: the only code that writes SQL (architecture §5.21).

Status transitions go through the CoverageEngine discipline: every transition
writes a task_events row with the actor (TD-011). The scheduler's next-task
query uses FOR UPDATE SKIP LOCKED (TD-002).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from wde.errors import DatabaseError
from wde.state.models import (
    Checkpoint,
    Engagement,
    ExplorationTask,
    LlmUsage,
    Role,
    TaskEvent,
)

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "DISCOVERED": {"QUEUED", "NOT_APPLICABLE"},
    "QUEUED": {"IN_PROGRESS", "NOT_APPLICABLE"},
    "IN_PROGRESS": {
        "VERIFIED", "PARTIAL", "BLOCKED", "FAILED",
        "NEEDS_REVIEW", "NEEDS_APPROVAL", "SUSPECT", "NOT_APPLICABLE",
    },
    "SUSPECT": {"VERIFIED", "QUEUED", "BLOCKED", "NEEDS_REVIEW", "NOT_APPLICABLE"},
    "NEEDS_APPROVAL": {"QUEUED", "NOT_APPLICABLE"},
    "NEEDS_REVIEW": {"VERIFIED", "QUEUED", "NOT_APPLICABLE"},
    "BLOCKED": {"QUEUED", "NOT_APPLICABLE"},
    "FAILED": {"QUEUED", "NOT_APPLICABLE"},
    "PARTIAL": {"QUEUED", "VERIFIED", "NOT_APPLICABLE"},
    "VERIFIED": set(),
    "NOT_APPLICABLE": set(),
}


@dataclass(frozen=True)
class EngagementRecord:
    id: uuid.UUID
    name: str
    target_url: str
    execution_profile: str
    external_side_effects: str
    status: str
    control_state: str
    configuration: dict
    authorization_ack: dict


class EngagementRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        name: str,
        target_url: str,
        environment: str,
        execution_profile: str,
        external_side_effects: str,
        configuration: dict,
        authorization_ack: dict,
        budget_cap_usd: float,
    ) -> uuid.UUID:
        row = Engagement(
            name=name,
            target_url=target_url,
            environment=environment,
            execution_profile=execution_profile,
            external_side_effects=external_side_effects,
            configuration=configuration,
            authorization_ack=authorization_ack,
            status="created",
            control_state="STOPPED",
            budget_cap_usd=budget_cap_usd,
        )
        self._session.add(row)
        await self._session.flush()
        return row.id

    async def add_role(
        self,
        engagement_id: uuid.UUID,
        *,
        role_name: str,
        credentials_ref: str,
        login_url: str,
        selectors: dict,
        success_indicator: str,
    ) -> uuid.UUID:
        row = Role(
            engagement_id=engagement_id,
            role_name=role_name,
            credentials_ref=credentials_ref,
            login_url=login_url,
            selectors=selectors,
            success_indicator=success_indicator,
        )
        self._session.add(row)
        await self._session.flush()
        return row.id

    async def get(self, engagement_id: uuid.UUID) -> EngagementRecord:
        row = await self._session.get(Engagement, engagement_id)
        if row is None:
            raise DatabaseError(f"Engagement not found: {engagement_id}")
        return EngagementRecord(
            id=row.id,
            name=row.name,
            target_url=row.target_url,
            execution_profile=row.execution_profile,
            external_side_effects=row.external_side_effects,
            status=row.status,
            control_state=row.control_state,
            configuration=row.configuration,
            authorization_ack=row.authorization_ack,
        )

    async def list_all(self) -> list[EngagementRecord]:
        rows = (await self._session.execute(select(Engagement).order_by(Engagement.created_at))).scalars().all()
        return [
            EngagementRecord(
                id=r.id, name=r.name, target_url=r.target_url,
                execution_profile=r.execution_profile,
                external_side_effects=r.external_side_effects,
                status=r.status, control_state=r.control_state,
                configuration=r.configuration, authorization_ack=r.authorization_ack,
            )
            for r in rows
        ]

    async def set_control_state(self, engagement_id: uuid.UUID, control_state: str) -> None:
        await self._session.execute(
            update(Engagement).where(Engagement.id == engagement_id).values(control_state=control_state)
        )

    async def set_status(self, engagement_id: uuid.UUID, status: str) -> None:
        await self._session.execute(
            update(Engagement).where(Engagement.id == engagement_id).values(status=status)
        )


class TaskRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        engagement_id: uuid.UUID,
        task_type: str,
        element_id: uuid.UUID | None = None,
        workflow_id: uuid.UUID | None = None,
        role_id: uuid.UUID | None = None,
        priority: int = 100,
        risk_category: str = "unknown",
        expected_network_evidence: str = "unknown",
        dedup_key: str | None = None,
    ) -> uuid.UUID:
        if dedup_key is not None:
            existing = await self._session.execute(
                select(ExplorationTask.id).where(
                    ExplorationTask.engagement_id == engagement_id,
                    ExplorationTask.dedup_key == dedup_key,
                )
            )
            found = existing.scalar_one_or_none()
            if found is not None:
                return found
        row = ExplorationTask(
            engagement_id=engagement_id,
            element_id=element_id,
            workflow_id=workflow_id,
            role_id=role_id,
            task_type=task_type,
            priority=priority,
            risk_category=risk_category,
            expected_network_evidence=expected_network_evidence,
            dedup_key=dedup_key,
        )
        self._session.add(row)
        await self._session.flush()
        await self._record_event(row.id, event_type="created", to_status=row.execution_status, actor="system")
        return row.id

    async def next_queued(self, engagement_id: uuid.UUID) -> ExplorationTask | None:
        """Deterministic next-task selection with SKIP LOCKED (TD-002)."""
        result = await self._session.execute(
            select(ExplorationTask)
            .where(
                ExplorationTask.engagement_id == engagement_id,
                ExplorationTask.execution_status == "QUEUED",
            )
            .order_by(ExplorationTask.priority, ExplorationTask.created_at, ExplorationTask.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        return result.scalar_one_or_none()

    async def transition(
        self, task_id: uuid.UUID, to_status: str, *, reason: str, payload: dict | None = None
    ) -> str:
        """Apply an allowed transition and audit it. Only this method changes status (TD-011)."""
        row = await self._session.get(ExplorationTask, task_id)
        if row is None:
            raise DatabaseError(f"Task not found: {task_id}")
        from_status = row.execution_status
        if from_status == to_status:
            # idempotent re-disposition (deduped task seen again); audit and return
            await self._record_event(task_id, event_type="transition", from_status=from_status,
                                     to_status=to_status, actor="coverage_engine", reason=reason,
                                     payload=payload)
            return to_status
        if to_status not in ALLOWED_TRANSITIONS.get(from_status, set()):
            raise DatabaseError(
                f"Illegal task transition {from_status} -> {to_status}",
                details={"task_id": str(task_id), "reason": reason},
            )
        row.execution_status = to_status
        row.updated_at = datetime.now(UTC)
        await self._record_event(
            task_id, event_type="transition", from_status=from_status,
            to_status=to_status, actor="coverage_engine", reason=reason,
            payload=payload,
        )
        return to_status

    async def ensure_queued(self, task_id: uuid.UUID) -> str:
        """Queue a freshly created task; already-live tasks are left untouched."""
        row = await self._session.get(ExplorationTask, task_id)
        if row is None:
            raise DatabaseError(f"Task not found: {task_id}")
        if row.execution_status == "DISCOVERED":
            return await self.transition(task_id, "QUEUED", reason="discovery reconciliation complete")
        return row.execution_status

    async def ensure_not_applicable(self, task_id: uuid.UUID, reason: str) -> str:
        """Disposition a freshly created task; live tasks are left untouched."""
        row = await self._session.get(ExplorationTask, task_id)
        if row is None:
            raise DatabaseError(f"Task not found: {task_id}")
        if row.execution_status == "DISCOVERED":
            return await self.transition(task_id, "NOT_APPLICABLE", reason=reason)
        return row.execution_status

    async def defer(self, task_id: uuid.UUID, *, penalty: int, reason: str) -> str:
        """Re-queue a FAILED task with degraded priority (KI-018 backoff)."""
        row = await self._session.get(ExplorationTask, task_id)
        if row is None:
            raise DatabaseError(f"Task not found: {task_id}")
        if row.execution_status != "FAILED":
            raise DatabaseError(
                f"Illegal defer: task is {row.execution_status}, not FAILED",
                details={"task_id": str(task_id), "reason": reason},
            )
        row.priority = (row.priority or 0) + penalty
        row.execution_status = "QUEUED"
        row.updated_at = datetime.now(UTC)
        await self._record_event(task_id, event_type="transition", from_status="FAILED",
                                 to_status="QUEUED", actor="coverage_engine", reason=reason)
        await self._session.flush()
        return "QUEUED"

    async def increment_retry(self, task_id: uuid.UUID) -> None:
        row = await self._session.get(ExplorationTask, task_id)
        if row is None:
            raise DatabaseError(f"Task not found: {task_id}")
        row.retry_count = (row.retry_count or 0) + 1
        row.updated_at = datetime.now(UTC)
        await self._session.flush()

    async def get(self, task_id: uuid.UUID) -> ExplorationTask | None:
        return await self._session.get(ExplorationTask, task_id)

    async def record_intent(self, task_id: uuid.UUID, intent: dict) -> None:
        """Two-phase execution: the intent record is written before the action (D-019)."""
        row = await self._session.get(ExplorationTask, task_id)
        if row is None:
            raise DatabaseError(f"Task not found: {task_id}")
        row.intent = intent
        row.updated_at = datetime.now(UTC)
        await self._record_event(task_id, event_type="intent", from_status=row.execution_status,
                                 to_status=row.execution_status, actor="orchestrator", payload=intent)

    async def events(self, task_id: uuid.UUID) -> list[TaskEvent]:
        result = await self._session.execute(
            select(TaskEvent).where(TaskEvent.task_id == task_id).order_by(TaskEvent.created_at)
        )
        return list(result.scalars().all())

    async def _record_event(
        self,
        task_id: uuid.UUID,
        *,
        event_type: str,
        from_status: str | None = None,
        to_status: str | None = None,
        actor: str,
        reason: str = "",
        payload: dict | None = None,
    ) -> None:
        self._session.add(
            TaskEvent(
                task_id=task_id,
                event_type=event_type,
                from_status=from_status,
                to_status=to_status,
                actor=actor,
                reason=reason,
                payload=payload or {},
            )
        )
        await self._session.flush()


class CheckpointRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save(
        self,
        *,
        engagement_id: uuid.UUID,
        role_id: uuid.UUID | None = None,
        browser_state_ref: uuid.UUID | None = None,
        current_task_id: uuid.UUID | None = None,
        workflow_state: dict | None = None,
        navigation_path_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        row = Checkpoint(
            engagement_id=engagement_id,
            role_id=role_id,
            browser_state_ref=browser_state_ref,
            current_task_id=current_task_id,
            workflow_state=workflow_state or {},
            navigation_path_id=navigation_path_id,
        )
        self._session.add(row)
        await self._session.flush()
        return row.id

    async def latest(self, engagement_id: uuid.UUID) -> Checkpoint | None:
        result = await self._session.execute(
            select(Checkpoint)
            .where(Checkpoint.engagement_id == engagement_id)
            .order_by(Checkpoint.created_at.desc(), Checkpoint.id.desc())  # UUIDv7 = time-ordered tiebreak
            .limit(1)
        )
        return result.scalar_one_or_none()


class LlmUsageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(
        self,
        *,
        engagement_id: uuid.UUID,
        role: str,
        provider: str,
        model: str,
        purpose: str,
        input_tokens: int,
        output_tokens: int,
        estimated_cost: float,
        cache_hit: bool = False,
        task_id: uuid.UUID | None = None,
    ) -> None:
        self._session.add(
            LlmUsage(
                engagement_id=engagement_id,
                task_id=task_id,
                role=role,
                provider=provider,
                model=model,
                purpose=purpose,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                estimated_cost=estimated_cost,
                cache_hit=cache_hit,
            )
        )
        await self._session.flush()

    async def total_cost(self, engagement_id: uuid.UUID) -> float:
        result = await self._session.execute(
            select(func.coalesce(func.sum(LlmUsage.estimated_cost), 0)).where(
                LlmUsage.engagement_id == engagement_id
            )
        )
        return float(result.scalar_one())
