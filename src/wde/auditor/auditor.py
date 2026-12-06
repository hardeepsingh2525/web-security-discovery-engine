"""DiscoveryAuditor (plan.md Module H, architecture §5.17, KI-005).

Deterministic-first reconciliation of what the discovery engine recorded
against what the page actually shows *right now*. Independence comes from
timing, mode and scroll-state variation — not from a second AI (H4: two agents
share the same framework blindness, so the deterministic passes are primary
and the visual pass is optional/secondary).

Passes (H1):
- ``timed_rescan``          fresh DOM-only scan after an auditor settle delay —
                            catches late-rendered controls the initial scan raced.
- ``a11y_reconciliation``   full multi-source scan (a11y enabled) — catches
                            elements missed when the primary pass ran degraded
                            or selector-blind.
- ``scroll_compare``        bottom-of-document scan — catches content only
                            reachable at scroll extremes.
- ``mutation_review``       brief live-mutation observation — flags surfaces
                            that were still changing when discovery concluded.
- ``visual`` (optional)     vision callable → boxes → elementFromPoint-resolved
                            observations (D-024) — secondary, mock in tests.
- ``keyboard_traversal``    bounded Tab sweep + command-palette probe (KI-023
                            refinement) — catches controls reachable only via
                            keyboard focus or keyboard-invoked overlays.

Discrepancy classes (H2):
- ``missing_element``  present now, absent from the recorded ledger → finding +
  a proposed DISCOVERED task (H3). The auditor **never** changes task status —
  it proposes; the CoverageEngine queues and disposes (TD-011).
- ``phantom_element``  recorded ledger entry absent from the fresh scan →
  finding recorded, no task (the surface moved; re-verification is the
  certification gate's concern).
- ``live_mutations``   dynamic content still arriving → informational finding.

Unresolved discrepancies block page certification (CoverageEngine.reconcile_page,
acceptance criterion 2).
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field

from playwright.async_api import Page

from wde.discovery.engine import DiscoveryEngine
from wde.discovery.mutation import MutationWatcher
from wde.discovery.reconcile import DiscoveredElement
from wde.discovery.sources import element_identity
from wde.exploration.keyboard import keyboard_probe
from wde.logging_setup import get_logger
from wde.state.models import AuditResult
from wde.state.repository import TaskRepository

log = get_logger(__name__)

RESOLUTION_OPEN = "open"
RESOLUTION_TASK_CREATED = "task_created"

SEVERITY_MAJOR = "major"
SEVERITY_MINOR = "minor"
SEVERITY_INFO = "info"

PASS_TIMED = "timed_rescan"
PASS_A11Y = "a11y_reconciliation"
PASS_SCROLL = "scroll_compare"
PASS_MUTATION = "mutation_review"
PASS_VISUAL = "visual"
PASS_KEYBOARD = "keyboard_traversal"


@dataclass
class AuditFinding:
    audit_type: str
    discrepancy: dict
    severity: str
    proposed_task_type: str | None = None
    observation: dict | None = None
    detected_by: list[str] = field(default_factory=list)


@dataclass
class AuditReport:
    page_id: uuid.UUID
    findings: list[AuditFinding]
    tasks_created: list[uuid.UUID]
    passes: dict = field(default_factory=dict)

    @property
    def unresolved(self) -> list[AuditFinding]:
        return self.findings


class DiscoveryAuditor:
    """Independent reconciliation passes; deterministic-first (KI-005)."""

    def __init__(
        self,
        session,
        *,
        engagement_id: uuid.UUID,
        discovery_factory=None,
        tasks: TaskRepository,
        vision=None,
        settle_ms: int = 900,
        max_rounds: int = 2,
        test_data_prefix: str = "wt-",
        role_id: uuid.UUID | None = None,
    ) -> None:
        self._session = session
        self._engagement_id = engagement_id
        self._discovery_factory = discovery_factory
        self._tasks = tasks
        self._vision = vision
        self._settle_ms = settle_ms
        self._max_rounds = max_rounds
        self._prefix = test_data_prefix
        self._role_id = role_id  # proposals execute under this role

    def _fresh_discovery(self) -> DiscoveryEngine:
        """A fresh engine instance per audit: independent in-memory state from
        the discovery engine whose ledger is being challenged."""
        if self._discovery_factory is not None:
            return self._discovery_factory()
        return DiscoveryEngine(enable_visual=False)

    async def audit_page(self, handle, *, page_id: uuid.UUID,
                         expected: dict[str, dict]) -> AuditReport:
        """Audit the current page surface against the recorded ledger.

        ``expected`` maps identity_hash → recorded observation (from
        interactive_elements.selector_candidates).
        """
        report = AuditReport(page_id=page_id, findings=[], tasks_created=[])
        auditor = self._fresh_discovery()

        # Pass 1: timed fresh rescan (dom-only, after a settle delay)
        await asyncio.sleep(self._settle_ms / 1000)
        timed = await auditor.scan(handle.page, dom_only=True)
        report.passes[PASS_TIMED] = {"elements": len(timed.elements)}
        self._diff(report, expected, timed.elements, PASS_TIMED)

        # Pass 2: full multi-source scan (a11y reconciliation)
        full = await auditor.scan(handle.page, dom_only=False)
        report.passes[PASS_A11Y] = {
            "elements": len(full.elements),
            "a11y_sourced": sum(1 for e in full.elements if "a11y" in e.sources),
        }
        self._diff(report, expected, full.elements, PASS_A11Y)

        # Pass 3: bottom-of-document scan (scroll extremes)
        await handle.page.evaluate("() => window.scrollTo(0, document.documentElement.scrollHeight)")
        await asyncio.sleep(self._settle_ms / 1000)
        bottom = await auditor.scan(handle.page, dom_only=True)
        await handle.page.evaluate("() => window.scrollTo(0, 0)")
        report.passes[PASS_SCROLL] = {"elements": len(bottom.elements)}
        self._diff(report, expected, bottom.elements, PASS_SCROLL)

        # Pass 4: live mutation review
        watcher = MutationWatcher(debounce_ms=300, max_per_page=5)
        await watcher.install(handle.page)
        mut = await watcher.wait_for_changes(handle.page, timeout_ms=1200)
        report.passes[PASS_MUTATION] = {
            "mutations_observed": mut.total_observed,
            "budget_exhausted": mut.budget_exhausted,
        }
        if mut.total_observed > 0:
            report.findings.append(AuditFinding(
                audit_type=PASS_MUTATION,
                discrepancy={"mutations": mut.total_observed,
                             "exhausted": mut.budget_exhausted},
                severity=SEVERITY_INFO,
            ))

        # Pass 5: visual (optional; D-024 verified candidates only)
        if self._vision is not None:
            from wde.discovery.visual import VisualScanner

            visual = VisualScanner(self._vision)
            candidates, vreport = await visual.scan(handle.page, list(full.elements))
            report.passes[PASS_VISUAL] = {
                "boxes": vreport.boxes, "merged": vreport.merged,
                "uncertain": len(vreport.uncertain),
            }
            new_visual = [
                DiscoveredElement(observation=o, identity_hash=element_identity(o), sources={"visual"})
                for o in candidates
            ]
            self._diff(report, expected, new_visual, PASS_VISUAL)

        # Pass 6: keyboard traversal (KI-023 — controls reachable only via
        # keyboard focus or keyboard-invoked overlays, e.g. command palettes).
        # The probe is read-only (Tab/Ctrl+K/Escape, no activation). Two
        # detections: (a) anything the probe left in the DOM diffs like any
        # other scan; (b) focused descriptors matching neither the ledger nor
        # any scanned element are findings of their own.
        probe = await keyboard_probe(handle.page)
        kb_scan = await auditor.scan(handle.page, dom_only=True)
        report.passes[PASS_KEYBOARD] = {
            "focused": len(probe.focused),
            "palette": probe.palette_found,
            "elements": len(kb_scan.elements),
        }
        self._diff(report, expected, kb_scan.elements, PASS_KEYBOARD)
        self._diff_focused(report, expected, kb_scan.elements, probe.focused)

        # propose BEFORE persisting: the proposal stamps proposed_task onto the
        # finding discrepancies, and the AuditResult rows must serialize WITH it
        # (otherwise the finding can never be resolved as task_created and the
        # D-049 convergence loop can never terminate)
        report.tasks_created = await self._propose_tasks(report)
        await self._persist(handle.page, page_id, report)
        log.info("audit.completed", page=str(page_id), findings=len(report.findings),
                 tasks=len(report.tasks_created),
                 passes={k: v for k, v in report.passes.items()})
        return report

    # -- comparison -----------------------------------------------------------

    NON_ACTIONABLE_TAGS = frozenset(
        {"section", "form", "label", "nav", "header", "footer", "main", "aside", "body", "html", "table",
         # containers that can RECEIVE focus but are not themselves controls:
         # the iframe's contents are a separate exploration surface (frame
         # observability), and dialog/object/embed are structural surfaces
         "iframe", "dialog", "object", "embed"}
    )

    def _diff(self, report: AuditReport, expected: dict[str, dict],
              found: list[DiscoveredElement], audit_type: str) -> None:
        for element in found:
            if element.collision or element.uncertain:
                continue  # uncertain identities are re-verified, not asserted
            if element.identity_hash in expected:
                continue
            if element.observation.get("tag") in self.NON_ACTIONABLE_TAGS:
                continue  # structural containers are not explorable controls
            finding = self._finding_for(element)
            existing = next(
                (f for f in report.findings
                 if f.audit_type not in {PASS_MUTATION}
                 and f.observation is not None
                 and f.observation.get("text") == element.observation.get("text")
                 and f.observation.get("ariaLabel") == element.observation.get("ariaLabel")
                 and f.observation.get("tag") == element.observation.get("tag")),
                None,
            )
            if existing is not None:
                if audit_type not in existing.detected_by:
                    existing.detected_by.append(audit_type)
                continue
            report.findings.append(finding)

    def _finding_for(self, element: DiscoveredElement) -> AuditFinding:
        from wde.exploration.planner import assign_op

        op = assign_op(element.observation)
        observation = dict(element.observation)
        return AuditFinding(
            audit_type="missing_element",
            discrepancy={
                "identity_hash": element.identity_hash,
                "tag": observation.get("tag", ""),
                "text": observation.get("text", "")[:60],
                "aria": observation.get("ariaLabel", ""),
            },
            severity=SEVERITY_MAJOR,
            proposed_task_type=op,
            observation=observation,
            detected_by=[],
        )

    def _diff_focused(self, report: AuditReport, expected: dict[str, dict],
                      scanned: list[DiscoveredElement], focused: list[dict]) -> None:
        """Keyboard-pass detection (b): a control the sweep *focused* that is
        neither in the recorded ledger nor in any fresh scan is a finding.
        Matching is by (tag, aria, text-prefix) — focus descriptors carry no
        struct-ctx identity (KI-014 discipline: plausible controls only, and
        structural/non-actionable tags are excluded)."""
        def key(tag: str, aria: str, text: str) -> tuple:
            return (tag, aria, text[:60])

        scanned_keys = {key(e.observation.get("tag", ""), e.observation.get("ariaLabel", ""),
                            e.observation.get("text", "")) for e in scanned}
        expected_keys = {key(o.get("tag", ""), o.get("ariaLabel", ""), o.get("text", ""))
                         for o in expected.values()}
        for info in focused:
            tag = info.get("tag", "")
            if not tag or tag in self.NON_ACTIONABLE_TAGS:
                continue
            aria, text = info.get("aria", ""), info.get("text", "")
            if key(tag, aria, text) in scanned_keys or key(tag, aria, text) in expected_keys:
                continue
            existing = next(
                (f for f in report.findings
                 if f.audit_type not in {PASS_MUTATION}
                 and f.observation is not None
                 and f.observation.get("text", "")[:60] == text[:60]
                 and f.observation.get("ariaLabel", "") == aria
                 and f.observation.get("tag") == tag),
                None,
            )
            if existing is not None:
                if PASS_KEYBOARD not in existing.detected_by:
                    existing.detected_by.append(PASS_KEYBOARD)
                continue
            from wde.exploration.planner import assign_op

            observation = {"tag": tag, "ariaLabel": aria, "text": text,
                           "role": info.get("role", ""), "type": info.get("type", ""),
                           "ancestorContext": []}
            report.findings.append(AuditFinding(
                audit_type="missing_element",
                discrepancy={"identity_hash": f"kb:{tag}:{aria}:{text[:40]}",
                             "tag": tag, "text": text[:60], "aria": aria,
                             "via": PASS_KEYBOARD},
                severity=SEVERITY_MAJOR,
                proposed_task_type=assign_op(observation),
                observation=observation,
                detected_by=[PASS_KEYBOARD],
            ))

    # -- persistence + proposals --------------------------------------------------

    async def _persist(self, page: Page, page_id: uuid.UUID, report: AuditReport) -> None:
        for finding in report.findings:
            resolution = RESOLUTION_OPEN
            if finding.audit_type == "missing_element":
                resolution = "pending_proposal"
            self._session.add(AuditResult(
                page_id=page_id,
                auditor_type=finding.audit_type,
                discrepancy=finding.discrepancy,
                severity=finding.severity,
                resolution_status=resolution,
            ))
        await self._session.flush()

    async def _propose_tasks(self, report: AuditReport) -> list[uuid.UUID]:
        """H3: findings for missed elements become proposed DISCOVERED tasks."""
        created: list[uuid.UUID] = []
        for finding in report.findings:
            if finding.audit_type != "missing_element" or finding.observation is None:
                continue
            observation = finding.observation
            from wde.exploration.planner import expected_evidence_for
            from wde.exploration.policy import suggest_risk_category

            op = finding.proposed_task_type or "click"
            dedup = f"{op}:audit:{finding.discrepancy.get('identity_hash', '')}"
            task_id = await self._tasks.create(
                engagement_id=self._engagement_id,
                task_type=op,
                risk_category=suggest_risk_category(op, observation),
                expected_network_evidence=expected_evidence_for(op, observation),
                dedup_key=dedup,
                role_id=self._role_id,
            )
            created.append(task_id)
            finding.discrepancy["proposed_task"] = str(task_id)
        if created:
            await self._session.flush()
        return created
