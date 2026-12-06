"""Orchestrator (plan.md §11): the exploration loop.

One asyncio flow per engagement run:

1. bootstrap: load the engagement, rebuild configuration, start the browser,
   authenticate ALL active roles in separate contexts (§8 — the element ledger
   is role-scoped per RF-1, so at least one role is required),
2. per-role exploration: each role navigates to the target and runs full-page
   exploration, form exploration, hierarchy + registry persistence, and task
   enqueueing (dedup per role/identity/op; role comparison persisted after all
   roles — D-042/D-044),
3. the loop: control-flag check → next QUEUED task (role-resolved dispatch) →
   coverage.begin → intent record (D-019) → executor → correlation +
   inventory persistence → enqueue new elements → coverage.complete →
   checkpoint → repeat,
4. audit rounds after the queue drains (bounded, proposals under the primary
   role), pause/stop via engagement control state (TD-003), runtime and task
   caps, FAILED-retry discipline.

The orchestrator owns no durable state; everything flows through PostgreSQL
(TD-001). The CoverageEngine is the only status writer (TD-011).
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wde.auditor.auditor import DiscoveryAuditor
from wde.authentication.authenticator import Authenticator
from wde.authentication.session_guardian import GuardianConfig, SessionGuardian
from wde.browser.driver import ChromiumDriver
from wde.browser.rate_limit import RateLimiter
from wde.correlation.correlator import Correlator
from wde.correlation.persistence import record_observation, upsert_endpoint
from wde.coverage.engine import CoverageEngine, TaskOutcome
from wde.discovery.engine import DiscoveryEngine
from wde.discovery.reconcile import DiscoveredElement
from wde.discovery.registry import ElementRegistry
from wde.engagement.config import EngagementSpec, parse_spec_dict, resolve_role_credentials
from wde.errors import ConfigError, WdeError
from wde.evidence.store import EvidenceStore
from wde.exploration.executor import ElementExecutor
from wde.exploration.planner import (
    MAX_HOVER_TASKS_PER_PAGE,
    DeterministicPlanner,
    assign_op,
    is_hover_candidate,
)
from wde.exploration.policy import PolicyGate
from wde.exploration.workflow_stack import WorkflowStack
from wde.forms.explorer import FormExplorer
from wde.hierarchy.builder import HierarchyBuilder
from wde.identity.state import route_of
from wde.logging_setup import get_logger
from wde.network.recorder import NetworkRecorder
from wde.scrolling.engine import ScrollingEngine
from wde.state.checkpoints import CheckpointManager
from wde.state.models import InteractiveElement, Role
from wde.state.path_replay import PathReplay
from wde.state.repository import TaskRepository

log = get_logger(__name__)


@dataclass
class RunSummary:
    executed: int = 0
    verified: int = 0
    needs_review: int = 0
    blocked: int = 0
    failed: int = 0
    paused: bool = False
    stopped: bool = False
    elements_discovered: int = 0
    tasks_enqueued: int = 0
    open_work: dict = field(default_factory=dict)
    forms_explored: int = 0
    audit_findings: int = 0
    audit_rounds: int = 0
    tasks_from_audit: int = 0
    notes: list[str] = field(default_factory=list)


class Orchestrator:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        engagement_id: uuid.UUID,
        *,
        headless: bool = True,
        max_tasks: int | None = None,
        settle_ms: int = 120,
        evidence_root: str = "./evidence",
    ) -> None:
        self._factory = session_factory
        self._engagement_id = engagement_id
        self._headless = headless
        self._max_tasks = max_tasks
        self._settle_ms = settle_ms
        self._evidence_root = evidence_root

    async def run(self, *, resume: bool = False) -> RunSummary:
        summary = RunSummary()
        async with self._factory() as session:
            return await self._run(session, summary, resume=resume)

    # -- internals -----------------------------------------------------------------

    async def _run(self, session: AsyncSession, summary: RunSummary, *, resume: bool) -> RunSummary:
        from wde.engagement.manager import EngagementManager

        manager = EngagementManager(session)
        record = await manager.get(self._engagement_id)
        config: EngagementSpec = parse_spec_dict(record.configuration)
        policy = PolicyGate.from_config(config)
        if record.control_state == "RUNNING" and not resume:
            raise WdeError(
                "engagement is already RUNNING; concurrent runs would corrupt "
                "the queue (§16 concurrency controls). Pause/stop it first."
            )
        await manager.set_control_state(self._engagement_id, "RUNNING")
        await manager.set_status(self._engagement_id, "running")

        rate_limiter = RateLimiter(
            enabled=config.rate_limit.enabled,
            max_requests_per_second=config.rate_limit.max_requests_per_second,
            action_delay_ms=config.rate_limit.action_delay_ms,
        )
        driver = ChromiumDriver(rate_limiter=rate_limiter)
        await driver.start({
            "headless": self._headless,
            "locale": config.browser.locale,
            "proxy": config.browser.proxy.model_dump() if config.browser.proxy else None,
        })
        try:
            await self._run_with_driver(session, manager, record, config, policy, driver,
                                        summary, resume=resume)
        finally:
            await driver.shutdown()
        return summary

    async def _run_with_driver(self, session, manager, record, config, policy, driver,
                               summary: RunSummary, *, resume: bool) -> None:
        coverage = CoverageEngine(session, self._engagement_id)
        planner = DeterministicPlanner(test_data_prefix=config.test_data.markers.prefix)
        evidence_store = EvidenceStore(self._evidence_root, self._factory, self._engagement_id)
        recorder = NetworkRecorder(
            target_host=urlsplit(record.target_url).netloc,
            max_body_bytes=config.network_capture.max_body_bytes,
            third_party_hosts=config.network_capture.third_party_hosts,
            evidence_store=evidence_store,
        )
        guardian = SessionGuardian(
            session, self._engagement_id, Authenticator(),
            GuardianConfig(
                unauthorized_statuses=tuple(config.session.unauthorized_statuses),
                login_path_patterns=tuple(config.session.login_path_patterns),
                auto_reauth=config.session.auto_reauth,
            ),
        )
        hierarchy = HierarchyBuilder(session, self._engagement_id, record.target_url)
        registry = ElementRegistry(session)
        checkpoints = CheckpointManager(session, self._engagement_id)
        tasks_repo = TaskRepository(session)
        correlator = Correlator(recorder)

        # -- Phase 8: authenticate ALL active roles (per-role contexts, RF-1) ----
        roles_ctx = await self._authenticate_roles(driver, config)
        for _role_row, _role_config, handle in roles_ctx:
            recorder.attach(handle.context)

        auditor = DiscoveryAuditor(
            session, engagement_id=self._engagement_id,
            discovery_factory=lambda: DiscoveryEngine(
                rescan_config=config.exploration.rescan.model_dump(), enable_visual=False),
            tasks=tasks_repo,
            settle_ms=config.exploration.audit.settle_ms,
            max_rounds=config.exploration.audit.max_rounds,
            test_data_prefix=config.test_data.markers.prefix,
            role_id=roles_ctx[0][0].id if roles_ctx else None,  # primary role
        )
        if resume:
            await self._resume_reconcile(coverage, summary)

        deadline = time.monotonic() + config.execution.max_runtime_minutes * 60
        executed_this_run = 0
        audit_round = 0
        initial_page_id: uuid.UUID | None = None
        initial_route = route_of(handle.page.url)

        # -- per-role exploration (§8): each role explores the surface in its
        # -- own context; the element ledger is role-scoped (RF-1)
        role_ctx_by_id: dict[uuid.UUID, dict] = {}
        for role_row, role_config, handle in roles_ctx:
            control = (await manager.get(self._engagement_id)).control_state
            if control in {"PAUSE_REQUESTED", "STOP_REQUESTED"}:
                break
            discovery = DiscoveryEngine(
                rescan_config=config.exploration.rescan.model_dump(), enable_visual=False)
            role_workflows = WorkflowStack(session, self._engagement_id, role_row.id)
            executor = ElementExecutor(
                policy=policy, recorder=recorder, discovery=discovery,
                path_replay=PathReplay(session, self._engagement_id, role_row.id),
                workflow_stack=role_workflows,
                guardian=guardian,
            )
            executor.set_test_data_prefix(config.test_data.markers.prefix)
            scrolling = ScrollingEngine(discovery, settle_ms=self._settle_ms)
            form_explorer = FormExplorer(
                session, policy=policy, recorder=recorder, workflows=role_workflows,
                test_data_prefix=config.test_data.markers.prefix,
                negative_probing=config.test_data.negative_probing,
            )

            async def fingerprint_of(page, _discovery=discovery):
                # reuse the scan's own (normalized, KI-017) fingerprint so the
                # recorded path-step fingerprints always match the pages rows
                scan = await _discovery.scan(page, dom_only=True)
                return scan.state_fingerprint

            path_id = await PathReplay(session, self._engagement_id, role_row.id).begin()
            await driver.navigate(handle, record.target_url)
            page_discovery, scroll_report = await scrolling.explore_page(handle.page)
            page_id = await hierarchy.record_page(
                route=page_discovery.route, title=page_discovery.page_title,
                state_fingerprint=page_discovery.state_fingerprint,
                scroll_status=scroll_report.scroll_status,
            )
            if initial_page_id is None:
                initial_page_id = page_id
                initial_route = route_of(handle.page.url)
            # page-surface workflow frame: every action on this surface records
            # an observed step (§7 transitions) until the run ends
            await role_workflows.push(name=f"page:{page_discovery.route}", kind="page")
            registry_result = await registry.persist(
                page_id=page_id, role_id=role_row.id, elements=page_discovery.elements,
            )
            summary.elements_discovered += len(page_discovery.elements)
            summary.tasks_enqueued += await self._enqueue(
                tasks_repo, planner, page_discovery.elements, registry_result.element_rows, role_row.id,
            )

            form_records = await form_explorer.explore_forms(
                handle, path_id=path_id, fingerprint_of=fingerprint_of,
                role_config=role_config, role_id=role_row.id,
            )
            summary.forms_explored += len(form_records)
            revealed = await discovery.scan(handle.page, dom_only=True)
            revealed_page_id = await hierarchy.record_page(
                route=revealed.route, title=revealed.page_title,
                state_fingerprint=revealed.state_fingerprint,
            )
            revealed_registry = await registry.persist(
                page_id=revealed_page_id, role_id=role_row.id, elements=revealed.elements,
            )
            summary.elements_discovered += len(revealed.elements)
            summary.tasks_enqueued += await self._enqueue(
                tasks_repo, planner, revealed.elements, revealed_registry.element_rows, role_row.id,
            )
            if config.exploration.keyboard_exploration:
                # G3/D-014 (opt-in): one keyboard sweep per (role, surface) —
                # bounded Tab traversal + command-palette probe. Page-scoped
                # dedup (no element): re-discovering the same surface never
                # re-sweeps it.
                sweep_id = await tasks_repo.create(
                    engagement_id=self._engagement_id,
                    task_type="key_sweep",
                    risk_category="1",
                    expected_network_evidence="none",
                    dedup_key=f"key_sweep:{role_row.id}:{page_discovery.state_fingerprint}",
                    role_id=role_row.id,
                )
                await tasks_repo.ensure_queued(sweep_id)
                summary.tasks_enqueued += 1
            await session.commit()

            role_ctx_by_id[role_row.id] = {
                "role_row": role_row, "role_config": role_config,
                "handle": handle, "driver": driver, "discovery": discovery,
                "executor": executor, "path_id": path_id,
                "fingerprint_of": fingerprint_of, "workflows": role_workflows,
            }

        # -- Phase 8: role comparison (§8) over the per-role ledgers -------------
        if len(roles_ctx) > 1:
            # §8 compares engagement-level role ledgers, NOT per-page rows:
            # role-differentiated surfaces legitimately produce different page
            # fingerprints (KI-017), and per-page comparison would hide every
            # cross-role match.
            from wde.roles.comparison import compare_role_sets, persist_role_visibility

            role_ledgers: dict[str, dict] = {}
            element_rows_by_role: dict[uuid.UUID, dict] = {}
            role_names: dict[uuid.UUID, str] = {}
            for role_row, _rc, _handle in roles_ctx:
                ledger, rows_by_id = await self._role_ledger(session, role_row.id)
                role_ledgers[role_row.role_name] = ledger
                element_rows_by_role[role_row.id] = rows_by_id
                role_names[role_row.id] = role_row.role_name
            comparisons = compare_role_sets(role_ledgers)
            differentiated = [c for c in comparisons if c.differentiated]
            persisted = await persist_role_visibility(
                session, engagement_id=self._engagement_id,
                element_rows_by_role=element_rows_by_role, comparisons=comparisons,
                role_ids_by_name={name: rid for rid, name in role_names.items()},
            )
            summary.notes.append(f"role comparison: {len(comparisons)} elements compared, "
                                 f"{len(differentiated)} role-differentiated, {persisted} matrix rows")
            await session.commit()

        # -- the execution loop (all roles' tasks, role-resolved dispatch) ---------
        while True:
            control = (await manager.get(self._engagement_id)).control_state
            if control == "PAUSE_REQUESTED":
                await manager.set_control_state(self._engagement_id, "PAUSED")
                await manager.set_status(self._engagement_id, "paused")
                summary.paused = True
                break
            if control == "STOP_REQUESTED":
                await manager.set_control_state(self._engagement_id, "STOPPED")
                await manager.set_status(self._engagement_id, "stopped")
                summary.stopped = True
                break
            if time.monotonic() > deadline:
                summary.notes.append("runtime cap reached")
                break
            if self._max_tasks is not None and executed_this_run >= self._max_tasks:
                summary.notes.append(f"task cap reached ({self._max_tasks})")
                break

            task = await tasks_repo.next_queued(self._engagement_id)
            if task is None:
                # queue drained: independent audit rounds (Module H) may propose
                # re-exploration tasks; bounded by max_rounds (convergence).
                # Audits run under the primary role's context and proposals
                # execute under that role (per-role auditing is Phase 8+ scope).
                if audit_round < config.exploration.audit.max_rounds and initial_page_id is not None:
                    audit_round += 1
                    primary_role_id = roles_ctx[0][0].id
                    primary_handle = role_ctx_by_id[primary_role_id]["handle"]
                    expected = await self._expected_elements(
                        session, initial_page_id, role_id=primary_role_id)
                    report = await auditor.audit_page(
                        primary_handle, page_id=initial_page_id, expected=expected)
                    summary.audit_findings += len(report.findings)
                    summary.audit_rounds = audit_round
                    proposed = await coverage.queue_auditor_proposals()
                    summary.tasks_from_audit += len(proposed)
                    await session.commit()
                    if proposed:
                        summary.notes.append(f"audit round {audit_round}: "
                                             f"{len(report.findings)} findings, {len(proposed)} tasks queued")
                        continue
                    summary.notes.append(f"audit round {audit_round}: no new findings; run complete")
                break  # queue drained

            ctx = (role_ctx_by_id.get(task.role_id or uuid.UUID(int=0))
                   or next(iter(role_ctx_by_id.values())))
            role_row, role_config, handle = ctx["role_row"], ctx["role_config"], ctx["handle"]

            # URL recovery BEFORE dispatch: a prior action may have navigated
            # away from the exploration surface (sign-out link, full-page form
            # post) or the session may have died; returning here never leaves a
            # task half-done. Route comparison, not prefix matching: a same-origin
            # raw-JSON route is still "away".
            if route_of(handle.page.url) != initial_route:
                await driver.navigate(handle, record.target_url)
                await handle.page.wait_for_load_state("domcontentloaded")
                if "/login" in handle.page.url and "/logout" not in handle.page.url:
                    reauth = await Authenticator().login(handle, role_row.role_name, role_config)
                    if not reauth.success:
                        summary.notes.append("recovery re-authentication failed; stopping run")
                        break
                    await driver.navigate(handle, record.target_url)
                    await handle.page.wait_for_load_state("domcontentloaded")

            await coverage.begin(task.id)
            try:
                outcome, result, observation, result_segment = await self._execute_task(
                    session, manager, record, handle, driver, tasks_repo, planner,
                    executor, discovery, hierarchy, registry, task, path_id,
                    fingerprint_of, role_row, role_config, summary,
                )
            except Exception as exc:  # noqa: BLE001 - per-task failures must be visible
                summary.notes.append(f"task {str(task.id)[:8]} raised {type(exc).__name__}: {exc}")
                try:
                    await coverage.complete(task.id, TaskOutcome(
                        success=False, error=f"{type(exc).__name__}: {exc}"))
                except Exception:  # noqa: BLE001
                    log.exception("coverage.complete failed after task exception")
                await session.commit()
                continue

            # -- Phase 7: correlate the action's segment and persist the
            # -- endpoint/observation inventory (attributed exchanges only;
            # -- baseline noise stays out of the inventory per D-013)
            if result_segment is not None:
                try:
                    results = correlator.correlate(
                        result_segment, action_label=str(observation.get("text", "")),
                        task_id=task.id, role_id=role_row.id,
                    )
                    host = urlsplit(record.target_url).netloc
                    for cr in results:
                        if cr.attribution != "action" or cr.confidence < 0.5:
                            continue
                        endpoint_id = await upsert_endpoint(
                            session, engagement_id=self._engagement_id, host=host,
                            method=cr.method, endpoint_path=cr.path,
                            path_template=cr.path_template, content_type=cr.content_type,
                        )
                        exchange = next((e for e in recorder.exchanges if e.id == cr.exchange_id), None)
                        await record_observation(
                            session, endpoint_id=endpoint_id, result=cr,
                            request_headers=exchange.request_headers if exchange else {},
                            request_body_ref=exchange.request_body_ref if exchange else None,
                            request_body_hash=exchange.request_body_sha256 if exchange else None,
                            response_headers=exchange.response_headers if exchange else {},
                            response_body_ref=exchange.response_body_ref if exchange else None,
                            role_id=role_row.id,
                        )
                except Exception as exc:  # noqa: BLE001 - inventory failures must not kill the loop
                    summary.notes.append(f"correlation failed for task {str(task.id)[:8]}: {exc}")
                    log.warning("correlation.persist_failed", error=str(exc))

            status = await coverage.complete(task.id, outcome)
            summary.executed += 1
            executed_this_run += 1
            _count(summary, status)
            if status == "FAILED" and await coverage.requeue_failed(task.id):
                summary.notes.append(f"task {str(task.id)[:8]} failed; re-queued for retry")
            await checkpoints.checkpoint(current_task_id=task.id)
            await session.commit()

        summary.open_work = await coverage.engagement_summary()
        if summary.open_work.get("QUEUED") or summary.open_work.get("IN_PROGRESS"):
            if not summary.paused and not summary.stopped:
                summary.notes.append(
                    f"loop ended with pending work: {summary.open_work}")
        for ctx in role_ctx_by_id.values():
            await ctx["workflows"].pop()  # close page-surface frames
        if not summary.paused and not summary.stopped:
            await manager.set_status(self._engagement_id, "completed")
            await manager.set_control_state(self._engagement_id, "STOPPED")
        else:
            await checkpoints.checkpoint()
        await session.commit()

    async def _execute_task(
        self, session, manager, record, handle, driver, tasks_repo, planner,
        executor, discovery, hierarchy, registry, task, path_id,
        fingerprint_of, role_row, role_config, summary,
    ):
        """Dispatch and execute one task; returns (outcome, executor result)."""
        observation = await self._observation_for(session, task.element_id)
        plan = planner.plan(observation, op=task.task_type)
        _apply_ai_value_override(plan, task.intent)
        await tasks_repo.record_intent(task.id, {
            "action": plan.op, "target": plan.target,
            "path_id": str(path_id), "expected_evidence": plan.expected_network_evidence,
        })

        prerequisite = await self._prerequisite_for(session, task.element_id)
        result = await executor.execute(
            handle, observation=observation, plan=plan, path_id=path_id,
            fingerprint_of=fingerprint_of, role_config=role_config, role_id=role_row.id,
            prerequisite=prerequisite,
        )
        outcome = result.outcome

        if result.post_discovery is not None and result.post_discovery.elements:
            post_page_id = await hierarchy.record_page(
                route=result.post_discovery.route,
                title=result.post_discovery.page_title,
                state_fingerprint=result.post_discovery.state_fingerprint,
            )
            # elements discovered behind a modal surface inherit the click
            # step as their execution prerequisite (path replay, D-015)
            modal_prerequisite = None
            if result.modal_opened and path_id is not None:
                modal_prerequisite = {"path_id": str(path_id), "step": result.click_step_index}
            post_registry = await registry.persist(
                page_id=post_page_id, role_id=role_row.id,
                elements=result.post_discovery.elements,
                prerequisite=modal_prerequisite,
            )
            summary.elements_discovered += len(result.post_discovery.elements)
            summary.tasks_enqueued += await self._enqueue(
                tasks_repo, planner, result.post_discovery.elements,
                post_registry.element_rows, role_row.id,
            )
        return outcome, result, observation, result.segment_id

    # -- helpers -------------------------------------------------------------------

    async def _authenticate_roles(self, driver, config: EngagementSpec) -> list[tuple]:
        """Authenticate ALL active roles, one browser context each (§8, RF-1).

        The element ledger is role-scoped, so at least one role must be
        configured. Each context is authenticated with that role's own
        credentials.
        """
        role_configs: list[tuple] = []
        async with self._factory() as session:
            role_rows = (await session.execute(
                select(Role).where(Role.engagement_id == self._engagement_id, Role.active)
                .order_by(Role.role_name)
            )).scalars().all()
            if not role_rows:
                raise ConfigError(
                    "exploration requires a configured role (element ledger is role-scoped, RF-1)"
                )
            for role_row in role_rows:
                role_configs.append((role_row, {
                    "credentials_ref": role_row.credentials_ref,
                    "login_url": role_row.login_url,
                    "selectors": role_row.selectors,
                    "success_indicator": role_row.success_indicator,
                }))
                resolve_role_credentials(role_row.credentials_ref)  # fail fast if secrets missing

        result_roles: list[tuple] = []
        for role_row, role_config in role_configs:
            handle = await driver.context_for(role=role_row.role_name)
            auth_result = await Authenticator().login(handle, role_row.role_name, role_config)
            if not auth_result.success:
                raise WdeError(
                    f"role '{role_row.role_name}' authentication failed: {auth_result.error}")
            result_roles.append((role_row, role_config, handle))
        return result_roles

    async def _resume_reconcile(self, coverage: CoverageEngine, summary: RunSummary) -> None:
        """I5/D-019: unfinished in-progress tasks become SUSPECT, then verify-then-repeat."""
        suspect = await coverage.suspend_unfinished()
        for task_id in suspect:
            # with no completion record the effect is unverified by definition;
            # the coverage engine decides by risk (never blindly repeat risky ops)
            status = await coverage.resolve_suspect(task_id, effect_verified=False)
            summary.notes.append(f"resume: suspect task {str(task_id)[:8]} -> {status}")

    async def _expected_elements(self, session: AsyncSession, page_id: uuid.UUID,
                                 role_id: uuid.UUID | None = None) -> dict:
        """The recorded ledger the auditor challenges: identity → observation.

        Role-scoped when a role is given (RF-1: the ledger is per-role)."""
        from wde.state.models import InteractiveElement

        query = select(InteractiveElement).where(InteractiveElement.page_id == page_id)
        if role_id is not None:
            query = query.where(InteractiveElement.role_id == role_id)
        rows = (await session.execute(query)).scalars().all()
        return {
            row.identity_hash: (row.selector_candidates or {}).get("observation", {})
            for row in rows
        }

    async def _element_rows_by_role(self, session: AsyncSession, page_id: uuid.UUID,
                                    role_id: uuid.UUID) -> dict[str, uuid.UUID]:
        rows = (await session.execute(
            select(InteractiveElement).where(
                InteractiveElement.page_id == page_id,
                InteractiveElement.role_id == role_id,
            )
        )).scalars().all()
        return {row.identity_hash: row.id for row in rows}

    async def _role_ledger(self, session: AsyncSession, role_id: uuid.UUID) -> tuple[dict, dict]:
        """Engagement-level role ledger for §8 comparison:
        (identity → observation, identity → element row id)."""
        rows = (await session.execute(
            select(InteractiveElement).where(InteractiveElement.role_id == role_id)
        )).scalars().all()
        ledger = {row.identity_hash: (row.selector_candidates or {}).get("observation", {})
                  for row in rows}
        rows_by_id = {row.identity_hash: row.id for row in rows}
        return ledger, rows_by_id

    async def _prerequisite_for(self, session: AsyncSession, element_id: uuid.UUID | None) -> dict | None:
        if element_id is None:
            return None
        from wde.state.models import InteractiveElement

        row = await session.get(InteractiveElement, element_id)
        if row is None:
            return None
        return (row.selector_candidates or {}).get("prerequisite")

    async def _observation_for(self, session: AsyncSession, element_id: uuid.UUID | None) -> dict:
        if element_id is None:
            return {}
        from wde.state.models import InteractiveElement

        row = await session.get(InteractiveElement, element_id)
        if row is None:
            return {}
        return (row.selector_candidates or {}).get("observation", {}) or {
            "tag": row.element_type,
            "ariaLabel": row.accessible_name,
        }

    async def _enqueue(
        self,
        tasks_repo: TaskRepository,
        planner: DeterministicPlanner,
        elements: list[DiscoveredElement],
        element_rows: dict,
        role_id: uuid.UUID,
    ) -> int:
        """Queue one task per (element, operation); hover tasks bounded (F8)."""
        enqueued = 0
        hover_budget = MAX_HOVER_TASKS_PER_PAGE
        for element in elements:
            if element.collision or element.uncertain:
                continue  # KI-004: uncertain identities are re-verified, not executed
            row_id = element_rows.get(element.identity_hash)
            if row_id is None:
                continue
            observation = element.observation
            label = (observation.get("text", "") + " " + observation.get("ariaLabel", "")).lower()
            if any(pat in label for pat in ("sign out", "signout", "log out", "logout")):
                # session preservation: dispositioned explicitly, never silently skipped
                skip_id = await tasks_repo.create(
                    engagement_id=self._engagement_id,
                    element_id=row_id,
                    task_type="click",
                    risk_category="2",
                    expected_network_evidence="none",
                    dedup_key=f"click:{role_id}:{element.identity_hash}",
                    role_id=role_id,
                )
                await tasks_repo.ensure_not_applicable(
                    skip_id, "logout control excluded from exploration (session preservation)"
                )
                enqueued += 1
                continue
            op = assign_op(observation)
            plan = planner.plan(observation, op=op)
            task_id = await tasks_repo.create(
                engagement_id=self._engagement_id,
                element_id=row_id,
                task_type=op,
                risk_category=plan.risk_category,
                expected_network_evidence=plan.expected_network_evidence,
                dedup_key=f"{op}:{role_id}:{element.identity_hash}",
                role_id=role_id,
            )
            await tasks_repo.ensure_queued(task_id)
            enqueued += 1

            if is_hover_candidate(observation) and hover_budget > 0:
                hover_plan = planner.plan_hover(observation)
                hover_id = await tasks_repo.create(
                    engagement_id=self._engagement_id,
                    element_id=row_id,
                    task_type="hover",
                    risk_category=hover_plan.risk_category,
                    expected_network_evidence="none",
                    dedup_key=f"hover:{role_id}:{element.identity_hash}",
                    role_id=role_id,
                )
                await tasks_repo.ensure_queued(hover_id)
                hover_budget -= 1
                enqueued += 1
        return enqueued


def _apply_ai_value_override(plan, intent: dict | None) -> None:
    """D-049: an AI-requested task may carry a specific value in its intent
    (the AI's only write path is a queued task). Honoured for the value-taking
    ops (fill, select); the executor validates select values against the
    element's real options and records an honest error on a mismatch."""
    if not intent or intent.get("source") != "ai":
        return
    ai_value = intent.get("input_value")
    if ai_value is not None and plan.op in {"fill", "select"}:
        plan.input_value = str(ai_value)


def _count(summary: RunSummary, status: str) -> None:
    if status == "VERIFIED":
        summary.verified += 1
    elif status == "NEEDS_REVIEW":
        summary.needs_review += 1
    elif status == "BLOCKED":
        summary.blocked += 1
    elif status == "FAILED":
        summary.failed += 1


async def run_to_convergence(engagement_id: uuid.UUID, *,
                             max_rounds: int = 3,
                             evidence_root: str = "./evidence") -> dict:
    """D-049 convergence loop: drive engine+auditor rounds until the CHECKABLE
    stopping condition holds — no open tasks, no open audit findings, and a
    full round that produced no executed work and no new tasks. The AI brain
    participates BETWEEN rounds (review_queue → enqueue_task); this loop never
    terminates on judgment, only on the ledger's state or the round cap.

    Residual NEEDS_REVIEW / FAILED / BLOCKED tasks are named in the returned
    state (and the gaps report), never silently accepted as 'covered'.
    """
    from wde.coverage.engine import CoverageEngine
    from wde.state.db import create_engine, create_session_factory

    rounds: list[dict] = []
    engine = create_engine()
    try:
        factory = create_session_factory(engine)
        for round_index in range(1, max_rounds + 1):
            summary = await Orchestrator(factory, engagement_id,
                                         evidence_root=evidence_root).run()
            async with factory() as session:
                state = await CoverageEngine(session, engagement_id).convergence_state()
            rounds.append({
                "round": round_index,
                "executed": summary.executed,
                "tasks_enqueued": summary.tasks_enqueued,
                "audit_rounds": summary.audit_rounds,
                "notes": summary.notes,
                "state": state,
            })
            if state["converged"] and summary.executed == 0 and summary.tasks_enqueued == 0:
                break  # a full round changed nothing: converged
        async with factory() as session:
            final_state = await CoverageEngine(session, engagement_id).convergence_state()
    finally:
        await engine.dispose()

    return {
        "engagement_id": str(engagement_id),
        "rounds": rounds,
        "converged": final_state["converged"],
        "final_state": final_state,
        "residual_note": "review items are named in the gaps report; the AI brain "
                         "resolves them between rounds via enqueue_task (D-049)",
    }
