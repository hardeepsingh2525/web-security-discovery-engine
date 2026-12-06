"""ReportingService (plan.md §14, architecture: CLI/reporting composition).

One method per §14 report; every method returns a JSON-canonical dict with a
``report`` name, ``generated_at`` stamp, ``meta`` (engagement, counts) and
tabular ``rows`` (plus nested ``sections`` where the domain demands it — API
and business-logic inventories). Exporters (exporters.py) convert the tabular
projection to CSV/HTML/XLSX; JSON remains the canonical form for everything.

Redaction (§6.6): header-style dicts pass through the logging redaction
processor before inclusion — exports can never leak values that capture-time
redaction already masked, and body CONTENT is never inlined into reports
(only evidence references).

Completion semantics (§12): the coverage report carries a deterministic
``completion`` field — ``complete`` only when no open tasks AND no unresolved
auditor findings remain; otherwise ``partial``. No percentage is ever emitted.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from wde.business_logic.inventory import build_business_logic_inventory
from wde.correlation.persistence import build_inventory as build_api_inventory
from wde.logging_setup import _redact_list as redact_list
from wde.logging_setup import _redact_mapping as redact_mapping
from wde.logging_setup import get_logger
from wde.state.models import (
    ApiEndpoint,
    ApiObservation,
    ApplicationNode,
    AuditResult,
    Evidence,
    ExplorationTask,
    FormField,
    InteractiveElement,
    LlmUsage,
    Page,
    RoleVisibility,
    Workflow,
)

log = get_logger(__name__)

OPEN_TASK_STATUSES = {"DISCOVERED", "QUEUED", "IN_PROGRESS", "SUSPECT"}


@dataclass
class ReportingService:
    session: AsyncSession
    engagement_id: uuid.UUID

    def _stamp(self, name: str, meta: dict[str, Any] | None = None,
               rows: list[dict] | None = None,
               sections: dict[str, Any] | None = None) -> dict:
        out: dict[str, Any] = {
            "report": name,
            "engagement_id": str(self.engagement_id),
            "generated_at": datetime.now(UTC).isoformat(),
            "meta": meta or {},
            "rows": rows or [],
        }
        if sections:
            out["sections"] = sections
        return out

    # -- 1. application hierarchy -------------------------------------------------

    async def hierarchy_report(self) -> dict:
        nodes = (await self.session.execute(
            select(ApplicationNode).where(ApplicationNode.engagement_id == self.engagement_id)
            .order_by(ApplicationNode.name)
        )).scalars().all()
        pages = (await self.session.execute(
            select(Page).join(ApplicationNode, Page.application_node_id == ApplicationNode.id)
            .where(ApplicationNode.engagement_id == self.engagement_id)
        )).scalars().all()
        rows = [{
            "node_id": str(n.id), "parent_id": str(n.parent_id) if n.parent_id else "",
            "type": n.node_type, "name": n.name, "route": n.route or "",
            "discovery_status": n.discovery_status,
        } for n in nodes]
        page_rows = [{
            "page_id": str(p.id), "route": p.route, "title": p.page_title,
            "state_fingerprint": p.state_fingerprint,
            "scroll_status": p.scroll_status,
            "verification_status": p.verification_status,
        } for p in pages]
        return self._stamp("hierarchy", meta={"nodes": len(rows), "pages": len(page_rows)},
                           rows=rows, sections={"pages": page_rows})

    # -- 2. functionality inventory -------------------------------------------------

    async def functionality_report(self) -> dict:
        """Every discovered functionality (element) with its exploration status.

        Elements without tasks carry an explicit disposition (uncertain /
        not enqueued) — plan.md §18.6: never silently skipped. Task statuses
        aggregate when an element has more than one op task.
        """

        # interactive_elements link to the engagement via page → node (no
        # engagement_id column by design; the ledger is role + page scoped)
        elements = (await self.session.execute(
            select(InteractiveElement)
            .join(Page, InteractiveElement.page_id == Page.id)
            .join(ApplicationNode, Page.application_node_id == ApplicationNode.id)
            .where(ApplicationNode.engagement_id == self.engagement_id)
        )).scalars().all()
        tasks = (await self.session.execute(
            select(ExplorationTask).where(ExplorationTask.engagement_id == self.engagement_id)
        )).scalars().all()
        by_element: dict[uuid.UUID, list] = {}
        for task in tasks:
            if task.element_id is not None:
                by_element.setdefault(task.element_id, []).append(task)

        pages = {p.id: p.route for p in (await self.session.execute(
            select(Page).join(ApplicationNode, Page.application_node_id == ApplicationNode.id)
            .where(ApplicationNode.engagement_id == self.engagement_id))).scalars().all()}

        rows: list[dict[str, Any]] = []
        for element in elements:
            element_tasks = by_element.get(element.id, [])
            if element_tasks:
                statuses = sorted({t.execution_status for t in element_tasks})
                status = ";".join(statuses)
            else:
                status = "not enqueued (dispositioned or uncertain identity)"
            route = pages.get(element.page_id, "")
            rows.append({
                "element_id": str(element.id),
                "route": route,
                "role_id": str(element.role_id) if element.role_id else None,
                "tag": element.element_type,
                "label": element.accessible_name or (element.selector_candidates or {}).get(
                    "observation", {}).get("text", "")[:60],
                "identity_hash": element.identity_hash,
                "interaction_status": element.interaction_status,
                "task_status": status,
            })
        return self._stamp(
            "functionality",
            meta={"elements": len(rows), "with_tasks": sum(1 for r in rows if "not enqueued" not in r["task_status"])},
            rows=rows,
        )

    # -- 3. API inventory ------------------------------------------------------------

    async def api_report(self) -> dict:
        return await build_api_inventory(self.session, self.engagement_id)

    # -- 4. form inventory -------------------------------------------------------------

    async def forms_report(self) -> dict:
        workflows = (await self.session.execute(
            select(Workflow).where(Workflow.engagement_id == self.engagement_id,
                                   Workflow.workflow_type == "form")
        )).scalars().all()
        fields = (await self.session.execute(
            select(FormField).join(Workflow, FormField.workflow_id == Workflow.id)
            .where(Workflow.engagement_id == self.engagement_id)
        )).scalars().all()
        rows = [{
            "workflow_id": str(f.workflow_id),
            "field_name": f.field_name,
            "label": f.field_label,
            "input_type": f.input_type,
            "required": f.required,
            "validation_rules": redact_mapping(f.validation_rules or {}),
            "conditional_dependencies": (
                redact_list(f.conditional_dependencies or [])
                if isinstance(f.conditional_dependencies, list)
                else redact_mapping(f.conditional_dependencies or {})
            ),
        } for f in fields]
        return self._stamp(
            "forms",
            meta={"forms": len(workflows), "fields": len(rows)},
            rows=rows,
            sections={"forms": [{"workflow_id": str(w.id), "name": w.name,
                                 "status": w.workflow_status} for w in workflows]},
        )

    # -- 5. business logic map -----------------------------------------------------------

    async def business_logic_report(self, role_names: dict[uuid.UUID, str] | None = None) -> dict:
        return await build_business_logic_inventory(self.session, self.engagement_id,
                                                    role_names=role_names)

    # -- 6. coverage report -----------------------------------------------------------------

    async def coverage_report(self) -> dict:
        task_counts = dict((await self.session.execute(
            select(ExplorationTask.execution_status, func.count(ExplorationTask.id))
            .where(ExplorationTask.engagement_id == self.engagement_id)
            .group_by(ExplorationTask.execution_status)
        )).all())
        open_tasks = sum(task_counts.get(s, 0) for s in OPEN_TASK_STATUSES)
        open_audits = (await self.session.execute(
            select(func.count(AuditResult.id))
            .join(Page, AuditResult.page_id == Page.id)
            .join(ApplicationNode, Page.application_node_id == ApplicationNode.id)
            .where(ApplicationNode.engagement_id == self.engagement_id,
                   AuditResult.resolution_status.in_(["open", "pending_proposal"]))
        )).scalar_one()
        element_count = (await self.session.execute(
            select(func.count(InteractiveElement.id))
            .join(Page, InteractiveElement.page_id == Page.id)
            .join(ApplicationNode, Page.application_node_id == ApplicationNode.id)
            .where(ApplicationNode.engagement_id == self.engagement_id)
        )).scalar_one()
        pages = (await self.session.execute(
            select(Page).join(ApplicationNode, Page.application_node_id == ApplicationNode.id)
            .where(ApplicationNode.engagement_id == self.engagement_id)
        )).scalars().all()
        unverified_pages = sum(1 for p in pages if p.verification_status != "verified")
        endpoints = (await self.session.execute(
            select(func.count(ApiEndpoint.id))
            .where(ApiEndpoint.engagement_id == self.engagement_id)
        )).scalar_one()
        observations = (await self.session.execute(
            select(func.count(ApiObservation.id))
            .where(ApiObservation.api_endpoint_id.in_(
                select(ApiEndpoint.id).where(ApiEndpoint.engagement_id == self.engagement_id)))
        )).scalar_one()
        workflows = (await self.session.execute(
            select(func.count(Workflow.id))
            .where(Workflow.engagement_id == self.engagement_id)
        )).scalar_one()

        # §12: completion claim is deterministic — complete only when nothing is
        # open and nothing unresolved; a percentage is never emitted.
        complete = open_tasks == 0 and open_audits == 0
        meta = {
            "completion": "complete" if complete else "partial",
            "open_tasks": open_tasks,
            "open_audit_findings": open_audits,
            "task_statuses": task_counts,
            "discovered_elements": element_count,
            "total_pages": len(pages),
            "unverified_pages": unverified_pages,
            "total_endpoints": endpoints,
            "total_api_observations": observations,
            "total_workflows": workflows,
        }
        page_rows = [{
            "route": p.route, "title": p.page_title,
            "verification_status": p.verification_status,
            "scroll_status": p.scroll_status,
        } for p in pages]
        return self._stamp("coverage", meta=meta, rows=page_rows)

    # -- 7. unresolved gaps --------------------------------------------------------------------

    async def gaps_report(self) -> dict:
        """§14 Report 7: everything the engine could not discover, execute,
        verify or certify — the honesty inventory (§12, §18)."""
        sections: dict[str, Any] = {}

        problem_tasks = (await self.session.execute(
            select(ExplorationTask).where(
                ExplorationTask.engagement_id == self.engagement_id,
                ExplorationTask.execution_status.in_(
                    {"NEEDS_REVIEW", "BLOCKED", "FAILED", "SUSPECT"}),
            )
        )).scalars().all()
        sections["problem_tasks"] = [{
            "task_id": str(t.id), "status": t.execution_status,
            "type": t.task_type, "blocker": redact_mapping(t.blocker or {}),
            "retry_count": t.retry_count,
        } for t in problem_tasks]

        open_audits = (await self.session.execute(
            select(AuditResult)
            .join(Page, AuditResult.page_id == Page.id)
            .join(ApplicationNode, Page.application_node_id == ApplicationNode.id)
            .where(ApplicationNode.engagement_id == self.engagement_id,
                   AuditResult.resolution_status.in_(["open", "pending_proposal"]))
        )).scalars().all()
        sections["open_audit_findings"] = [{
            "page_id": str(a.page_id), "auditor_type": a.auditor_type,
            "severity": a.severity, "discrepancy": a.discrepancy,
        } for a in open_audits]

        uncertain = (await self.session.execute(
            select(InteractiveElement)
            .join(Page, InteractiveElement.page_id == Page.id)
            .join(ApplicationNode, Page.application_node_id == ApplicationNode.id)
            .where(ApplicationNode.engagement_id == self.engagement_id,
                   InteractiveElement.interaction_status == "uncertain")
        )).scalars().all()
        sections["uncertain_elements"] = [{"element_id": str(e.id),
                                           "identity": e.identity_hash} for e in uncertain]

        unverified = (await self.session.execute(
            select(Page).join(ApplicationNode, Page.application_node_id == ApplicationNode.id)
            .where(ApplicationNode.engagement_id == self.engagement_id,
                   Page.verification_status != "verified")
        )).scalars().all()
        sections["unverified_pages"] = [{"page_id": str(p.id), "route": p.route,
                                         "status": p.verification_status} for p in unverified]

        not_observed = (await self.session.execute(
            select(RoleVisibility).where(
                RoleVisibility.engagement_id == self.engagement_id,
                RoleVisibility.visibility_status == "not_observed",
            )
        )).scalars().all()
        sections["role_not_observed"] = [{
            "element_id": str(v.element_id), "role_id": str(v.role_id),
        } for v in not_observed]

        rows = (sections["problem_tasks"] + sections["open_audit_findings"]
                + sections["uncertain_elements"] + sections["unverified_pages"]
                + sections["role_not_observed"])
        return self._stamp("gaps", meta={"total_gap_entries": len(rows)}, rows=rows,
                           sections=sections)

    # -- cost report ---------------------------------------------------------------------------

    async def cost_report(self) -> dict:
        usages = (await self.session.execute(
            select(LlmUsage).where(LlmUsage.engagement_id == self.engagement_id)
            .order_by(LlmUsage.created_at)
        )).scalars().all()
        rows: list[dict[str, Any]] = [{
            "task_id": str(u.task_id) if u.task_id else "",
            "role": u.role, "provider": u.provider, "model": u.model,
            "purpose": u.purpose,
            "input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
            "estimated_cost": float(u.estimated_cost),
            "cache_hit": u.cache_hit,
            "at": u.created_at.isoformat(),
        } for u in usages]
        rows_cast: list[dict[str, Any]] = [
            {k: (v if v is not None else "") for k, v in r.items()} for r in rows
        ]
        rows = rows_cast
        total_cost = sum(r["estimated_cost"] for r in rows)
        total_in = sum(r["input_tokens"] for r in rows)
        total_out = sum(r["output_tokens"] for r in rows)
        by_model: dict[str, dict] = {}
        for r in rows:
            key = f"{r['provider']}/{r['model']}"
            entry = by_model.setdefault(key, {"calls": 0, "input_tokens": 0,
                                              "output_tokens": 0, "estimated_cost": 0.0})
            entry["calls"] += 1
            entry["input_tokens"] += r["input_tokens"]
            entry["output_tokens"] += r["output_tokens"]
            entry["estimated_cost"] = round(entry["estimated_cost"] + r["estimated_cost"], 6)
        return self._stamp(
            "llm_cost",
            meta={
                "engagement_total_cost": round(total_cost, 6),
                "engagement_total_calls": len(rows),
                "engagement_input_tokens": total_in,
                "engagement_output_tokens": total_out,
                "by_model": by_model,
            },
            rows=rows,
        )

    # -- evidence manifest ----------------------------------------------------------------------

    async def evidence_report(self) -> dict:
        rows = (await self.session.execute(
            select(Evidence).where(Evidence.engagement_id == self.engagement_id)
        )).scalars().all()
        out = [{
            "id": str(e.id), "type": e.evidence_type, "sha256": e.sha256,
            "size_bytes": e.size_bytes, "file_reference": e.file_reference,
            "task_id": str(e.task_id) if e.task_id else None,
        } for e in rows]
        return self._stamp("evidence", meta={"total": len(out)}, rows=out)

    # -- engagement comparison ---------------------------------------------------------------------

    async def engagement_comparison(self, other_ids: list[uuid.UUID]) -> dict:
        from wde.engagement.manager import EngagementManager

        all_ids = [self.engagement_id, *other_ids]
        manager = EngagementManager(self.session)
        comparisons = []
        for eid in all_ids:
            record = await manager.get(eid)
            coverage = await self.coverage_report_for(eid)
            comparisons.append({
                "engagement_id": str(eid),
                "name": record.name,
                "status": record.status,
                "completion": coverage["meta"]["completion"],
                "task_statuses": coverage["meta"]["task_statuses"],
                "discovered_elements": coverage["meta"]["discovered_elements"],
                "total_endpoints": coverage["meta"]["total_endpoints"],
            })
        return self._stamp("engagement_comparison", meta={"compared": len(comparisons)},
                           rows=comparisons)

    async def coverage_report_for(self, engagement_id: uuid.UUID) -> dict:
        scoped = ReportingService(self.session, engagement_id)
        return await scoped.coverage_report()
