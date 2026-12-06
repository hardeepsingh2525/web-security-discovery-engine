"""CoverageEngine (plan.md Module I, architecture §5.19).

The only component allowed to change task status (TD-011) — enforced by
convention here plus the audited ``TaskRepository.transition`` discipline.

Evidence gates (I3 + D-007):
- ``expected_network_evidence: none`` + success          → VERIFIED
- ``unknown`` + success + request captured               → VERIFIED
- ``unknown`` + success + no request                     → NEEDS_REVIEW
- ``required`` + success + request captured              → VERIFIED
- ``required`` + success + no request                    → NEEDS_REVIEW
- policy refusal                                         → BLOCKED
- execution exception                                    → FAILED (orchestrator re-queues while retries remain)
- intent written, completion never recorded (resume)     → SUSPECT → verify-then-repeat (D-019)
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from wde.logging_setup import get_logger
from wde.state.models import ExplorationTask
from wde.state.repository import TaskRepository

log = get_logger(__name__)

MAX_RETRIES = 3


@dataclass
class TaskOutcome:
    success: bool = False
    policy_refusal: str | None = None
    error: str | None = None
    network_captured: bool = False
    classification: str = "other"
    new_elements: int = 0
    exchanges: list[dict] = field(default_factory=list)
    disposition: str = ""  # free-form evidence note recorded on the transition
    modal_opened: bool = False
    dropdown_options: int = 0
    upload_metadata: dict | None = None


class CoverageEngine:
    def __init__(self, session: AsyncSession, engagement_id: uuid.UUID) -> None:
        self._session = session
        self._engagement_id = engagement_id
        self._tasks = TaskRepository(session)

    async def begin(self, task_id: uuid.UUID) -> None:
        await self._tasks.transition(task_id, "IN_PROGRESS", reason="dispatched by orchestrator")

    async def complete(self, task_id: uuid.UUID, outcome: TaskOutcome) -> str:
        row = await self._tasks_status(task_id)
        expected = row["expected_network_evidence"] if row else "unknown"

        if outcome.policy_refusal:
            status = await self._tasks.transition(
                task_id, "BLOCKED", reason=f"policy: {outcome.policy_refusal}",
                payload={"classification": outcome.classification},
            )
        elif not outcome.success:
            status = await self._fail(task_id, outcome)
        else:
            status = await self._verify_or_review(task_id, expected, outcome)

        log.info("coverage.completed", task=str(task_id), status=status,
                 expected_evidence=expected, network=outcome.network_captured)
        return status

    async def _verify_or_review(self, task_id: uuid.UUID, expected: str, outcome: TaskOutcome) -> str:
        if expected == "none":
            return await self._tasks.transition(
                task_id, "VERIFIED", reason="UI-only evidence; no network evidence expected",
                payload=self._payload(outcome),
            )
        if outcome.network_captured:
            return await self._tasks.transition(
                task_id, "VERIFIED",
                reason=f"request captured and classified {outcome.classification}",
                payload=self._payload(outcome),
            )
        if expected == "required":
            return await self._tasks.transition(
                task_id, "NEEDS_REVIEW",
                reason="network evidence required by disposition but none captured",
                payload=self._payload(outcome),
            )
        return await self._tasks.transition(
            task_id, "NEEDS_REVIEW",
            reason="unknown disposition without network evidence; human review",
            payload=self._payload(outcome),
        )

    async def _fail(self, task_id: uuid.UUID, outcome: TaskOutcome) -> str:
        row = await self._tasks_status(task_id)
        retry_count = (row or {}).get("retry_count", 0)
        return await self._tasks.transition(
            task_id, "FAILED",
            reason=outcome.error or "execution failed",
            payload={"retry_count": retry_count, "classification": outcome.classification},
        )

    RETRY_PRIORITY_PENALTY = 100  # KI-018: re-queued failures sort after fresh work

    async def requeue_failed(self, task_id: uuid.UUID) -> bool:
        """Re-queue a FAILED task while retries remain, with a priority penalty
        so a persistently failing task cannot starve fresh work (KI-018)."""
        row = await self._tasks_status(task_id)
        if row is None or row["retry_count"] >= MAX_RETRIES:
            return False
        await self._tasks.increment_retry(task_id)
        await self._tasks.defer(task_id, penalty=self.RETRY_PRIORITY_PENALTY,
                                reason=f"retry {row['retry_count'] + 1}")
        return True

    # -- resume (I5, D-019) ------------------------------------------------------

    async def suspend_unfinished(self) -> list[uuid.UUID]:
        """IN_PROGRESS tasks with an open intent become SUSPECT (resume path)."""
        rows = await self._tasks_in_status("IN_PROGRESS")
        suspect: list[uuid.UUID] = []
        for row in rows:
            if row.get("intent"):
                await self._tasks.transition(row["id"], "SUSPECT",
                                             reason="resume: intent without completion")
                suspect.append(row["id"])
        return suspect

    async def resolve_suspect(self, task_id: uuid.UUID, *, effect_verified: bool) -> str:
        """Verify-then-repeat: verified effects are VERIFIED; else re-queue safe work.

        Risky (category 3 / unknown) unverified operations go to NEEDS_REVIEW —
        never blindly repeated after a crash (§11).
        """
        row = await self._tasks_status(task_id)
        risk = (row or {}).get("risk_category", "unknown")
        if effect_verified:
            return await self._tasks.transition(task_id, "VERIFIED", reason="SUSPECT effect verified")
        if risk in {"1", "2"}:
            return await self._tasks.transition(task_id, "QUEUED", reason="SUSPECT re-run of safe operation")
        return await self._tasks.transition(task_id, "NEEDS_REVIEW",
                                            reason="SUSPECT unverified risky operation; human review")

    # -- page reconciliation (I4, basic gate) --------------------------------------

    async def reconcile_page(self, page_id: uuid.UUID) -> dict:
        """A page is certifiable when no open tasks remain on its elements AND
        no unresolved auditor discrepancies remain (§16 Phase 6 AC2)."""
        from wde.state.models import AuditResult, ExplorationTask, InteractiveElement

        open_counts: dict[str, int] = {}
        rows = (await self._session.execute(
            select(ExplorationTask.execution_status, func.count(ExplorationTask.id))
            .join(InteractiveElement, ExplorationTask.element_id == InteractiveElement.id)
            .where(InteractiveElement.page_id == page_id)
            .group_by(ExplorationTask.execution_status)
        )).all()
        for status, count in rows:
            open_counts[status] = count
        open_work = sum(count for status, count in rows
                        if status in {"DISCOVERED", "QUEUED", "IN_PROGRESS", "SUSPECT"})

        open_audits = (await self._session.execute(
            select(func.count(AuditResult.id)).where(
                AuditResult.page_id == page_id,
                AuditResult.resolution_status.in_(["open", "pending_proposal"]),
            )
        )).scalar_one()

        certifiable = open_work == 0 and open_audits == 0
        verdict = {
            "page_id": str(page_id),
            "statuses": open_counts,
            "open_work": open_work,
            "open_audit_findings": open_audits,
            "certifiable": certifiable,
        }
        log.info("coverage.page_reconciled", **verdict)
        return verdict

    async def queue_auditor_proposals(self) -> list[uuid.UUID]:
        """Re-exploration workflow (H3): queue auditor-proposed DISCOVERED tasks."""
        return await self.queue_proposals("audit")

    async def queue_proposals(self, source: str) -> list[uuid.UUID]:
        """Queue DISCOVERED tasks proposed by a source (``audit``, ``ai``).

        Proposers create DISCOVERED tasks with ``<op>:<source>:...`` dedup keys;
        the CoverageEngine disposes — only it transitions them to QUEUED
        (TD-011). Used by the auditor (H3) and by AI requests (D-049)."""
        from wde.state.models import AuditResult, ExplorationTask

        rows = (await self._session.execute(
            select(ExplorationTask).where(
                ExplorationTask.engagement_id == self._engagement_id,
                ExplorationTask.execution_status == "DISCOVERED",
                ExplorationTask.dedup_key.like(f"%:{source}:%"),
            )
        )).scalars().all()
        queued: list[uuid.UUID] = []
        for row in rows:
            await self._tasks.transition(row.id, "QUEUED", reason=f"{source} proposal accepted")
            queued.append(row.id)
            if source == "audit":
                # the finding has been handed to the queue: mark it resolved as
                # task_created (the auditor records proposed_task on the
                # discrepancy) so convergence accounting doesn't double-count it
                await self._session.execute(
                    update(AuditResult)
                    .where(
                        AuditResult.discrepancy["proposed_task"].astext == str(row.id),
                        AuditResult.resolution_status == "pending_proposal",
                    )
                    .values(resolution_status="task_created")
                )
        if source == "audit":
            # proposals whose tasks already progressed past DISCOVERED (verified,
            # failed, blocked...) have been handled: their re-proposed findings
            # resolve as task_created too — otherwise every audit round re-files
            # the same finding and the loop can never converge
            from sqlalchemy import Text, cast

            await self._session.execute(
                update(AuditResult)
                .where(
                    AuditResult.discrepancy["proposed_task"].astext.in_(
                        select(cast(ExplorationTask.id, Text)).where(
                            ExplorationTask.engagement_id == self._engagement_id,
                            ExplorationTask.execution_status != "DISCOVERED",
                        )),
                    AuditResult.resolution_status == "pending_proposal",
                )
                .values(resolution_status="task_created")
            )
        return queued

    async def convergence_state(self) -> dict:
        """D-049: the checkable stopping condition for the AI-driven loop.

        ``converged`` is TRUE only when no task is open (DISCOVERED / QUEUED /
        IN_PROGRESS / SUSPECT) AND no audit finding is unresolved. Terminal
        NEEDS_REVIEW / FAILED / BLOCKED tasks do NOT block convergence — they
        are named residuals; the gaps report carries them.
        """
        from wde.state.models import ApplicationNode, AuditResult, ExplorationTask, Page

        counts = dict((await self._session.execute(
            select(ExplorationTask.execution_status, func.count(ExplorationTask.id))
            .where(ExplorationTask.engagement_id == self._engagement_id)
            .group_by(ExplorationTask.execution_status)
        )).all())
        open_statuses = {"DISCOVERED", "QUEUED", "IN_PROGRESS", "SUSPECT"}
        open_tasks = sum(n for s, n in counts.items() if s in open_statuses)
        review_statuses = {"NEEDS_REVIEW", "FAILED", "BLOCKED"}
        review_items = sum(n for s, n in counts.items() if s in review_statuses)

        open_audits = (await self._session.execute(
            select(func.count(AuditResult.id))
            .join(Page, AuditResult.page_id == Page.id)
            .join(ApplicationNode, Page.application_node_id == ApplicationNode.id)
            .where(ApplicationNode.engagement_id == self._engagement_id,
                   AuditResult.resolution_status.in_(["open", "pending_proposal"]),
                   # informational findings (live mutations) are observations of
                   # dynamic surfaces, not actionable work: they are named
                   # residuals, not convergence blockers (D-049)
                   AuditResult.severity != "info",
            )
        )).scalar_one()
        informational = (await self._session.execute(
            select(func.count(AuditResult.id))
            .join(Page, AuditResult.page_id == Page.id)
            .join(ApplicationNode, Page.application_node_id == ApplicationNode.id)
            .where(ApplicationNode.engagement_id == self._engagement_id,
                   AuditResult.resolution_status.in_(["open", "pending_proposal"]),
                   AuditResult.severity == "info",
            )
        )).scalar_one()

        return {
            "task_status_counts": counts,
            "open_tasks": open_tasks,
            "open_audit_findings": int(open_audits),
            "informational_findings": int(informational),
            "review_items": review_items,
            "converged": open_tasks == 0 and int(open_audits) == 0,
            "stopping_condition": "no open tasks AND no actionable open audit "
                                  "findings; review items and informational "
                                  "findings are named residuals (gaps report)",
        }

    async def engagement_summary(self) -> dict:

        rows = (await self._session.execute(
            select(ExplorationTask.execution_status, func.count(ExplorationTask.id))
            .where(ExplorationTask.engagement_id == self._engagement_id)
            .group_by(ExplorationTask.execution_status)
        )).all()
        summary = {status: count for status, count in rows}
        summary["total"] = sum(summary.values())
        return summary

    # -- helpers -----------------------------------------------------------------

    async def _tasks_status(self, task_id: uuid.UUID) -> dict | None:
        from wde.state.models import ExplorationTask

        row = await self._session.get(ExplorationTask, task_id)
        if row is None:
            return None
        return {
            "id": row.id,
            "execution_status": row.execution_status,
            "expected_network_evidence": row.expected_network_evidence,
            "risk_category": row.risk_category,
            "retry_count": row.retry_count,
            "intent": row.intent,
        }

    async def _tasks_in_status(self, status: str) -> list[dict]:
        from wde.state.models import ExplorationTask

        rows = (await self._session.execute(
            select(ExplorationTask).where(
                ExplorationTask.engagement_id == self._engagement_id,
                ExplorationTask.execution_status == status,
            )
        )).scalars().all()
        statuses = [await self._tasks_status(r.id) for r in rows]
        return [s for s in statuses if s is not None]

    def _payload(self, outcome: TaskOutcome) -> dict:
        return {
            "classification": outcome.classification,
            "new_elements": outcome.new_elements,
            "network_captured": outcome.network_captured,
            "disposition": outcome.disposition,
            "exchanges": outcome.exchanges[:10],
        }
