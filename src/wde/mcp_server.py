"""MCP server (NFR-8 / D-040): a thin stdio adapter over existing service
functions — zero business logic lives here.

Every tool opens a short session and delegates to the SAME service the CLI
uses (EngagementManager, Orchestrator, CoverageEngine, ReportingService,
build_inventory). PolicyGate is not bypassable: run_start drives the
Orchestrator, which authorizes every operation exactly as a CLI-driven run
would; this adapter exposes no execution primitive of its own.

Dependency: the ``mcp`` package (optional extra ``[mcp]``). The import is
lazy — the engine itself never requires it.

Run: ``wde-mcp`` (console script) or ``python -m wde.mcp_server``; an MCP
client launches it over stdio.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from wde.errors import ConfigError, WdeError
from wde.logging_setup import get_logger

log = get_logger(__name__)

SERVER_NAME = "web-discovery-engine"
SERVER_VERSION = "0.1.0"

REPORT_METHODS = {
    "hierarchy": "hierarchy_report",
    "functionality": "functionality_report",
    "api": "api_report",
    "forms": "forms_report",
    "business-logic": "business_logic_report",
    "coverage": "coverage_report",
    "gaps": "gaps_report",
    "cost": "cost_report",
    "evidence": "evidence_report",
}


@asynccontextmanager
async def _session() -> AsyncIterator[Any]:
    """One short-lived session per tool call (CLI-equivalent wiring).

    Yields the session with two attributes the D-049 tools need: ``factory``
    (for evidence-store short transactions) and ``evidence_root``.
    """
    import os

    from wde.state.db import create_engine, create_session_factory

    engine = create_engine()
    try:
        factory = create_session_factory(engine)
        async with factory() as session:
            session.factory = factory  # type: ignore[attr-defined]
            session.evidence_root = os.environ.get("WDE_EVIDENCE_ROOT", "./evidence")  # type: ignore[attr-defined]
            yield session
            await session.commit()
    finally:
        await engine.dispose()


def _serialize(value: Any) -> str:
    return json.dumps(value, indent=2, default=str)


def _tool_error(exc: Exception) -> str:
    """Surface engine errors to the client without leaking trace details."""
    if isinstance(exc, WdeError):
        return _serialize({"error": str(exc)})
    return _serialize({"error": f"{type(exc).__name__}: {exc}"})


def build_server() -> Any:
    """Construct the MCP server with its tool surface. Requires the ``mcp``
    package (``pip install -e '.[mcp]'``)."""
    try:
        from mcp.server.mcpserver import MCPServer
    except ModuleNotFoundError as exc:  # pragma: no cover - environment guard
        raise ConfigError(
            "the 'mcp' package is required for the MCP server "
            "(install with: pip install -e '.[mcp]')") from exc

    server: Any = MCPServer(
        SERVER_NAME,
        instructions=(
            "Web-discovery-engine: evidence-based web application discovery. "
            "Reports and inventories are read-only evidence; run_start drives "
            "the same PolicyGate-gated orchestrator as the CLI."
        ),
        version=SERVER_VERSION,
    )

    # -- engagements ---------------------------------------------------------

    @server.tool()
    async def engagement_list() -> str:
        """List every engagement (id, name, target URL, status, control state)."""
        try:
            from wde.engagement.manager import EngagementManager

            async with _session() as session:
                rows = await EngagementManager(session).list_all()
            return _serialize([{
                "id": str(r.id), "name": r.name, "target_url": r.target_url,
                "status": r.status, "control_state": r.control_state,
                "execution_profile": r.execution_profile,
            } for r in rows])
        except Exception as exc:  # noqa: BLE001 - reported to the client
            return _tool_error(exc)

    @server.tool()
    async def engagement_show(engagement_id: str) -> str:
        """Show one engagement's full record (configuration snapshot included)."""
        try:
            from wde.engagement.manager import EngagementManager

            async with _session() as session:
                record = await EngagementManager(session).get(uuid.UUID(engagement_id))
            return _serialize({
                "id": str(record.id), "name": record.name,
                "target_url": record.target_url, "status": record.status,
                "control_state": record.control_state,
                "execution_profile": record.execution_profile,
                "configuration": record.configuration,
            })
        except Exception as exc:  # noqa: BLE001
            return _tool_error(exc)

    @server.tool()
    async def engagement_validate(file_path: str) -> str:
        """Validate an engagement configuration file without creating it."""
        try:
            from wde.engagement.config import load_spec_file

            spec = load_spec_file(file_path)
            return _serialize({"valid": True, "name": spec.engagement.name,
                               "profile": spec.execution.profile,
                               "roles": len(spec.roles)})
        except WdeError as exc:
            return _serialize({"valid": False, "errors": [exc.message]})
        except Exception as exc:  # noqa: BLE001
            return _tool_error(exc)

    @server.tool()
    async def engagement_create(file_path: str) -> str:
        """Create an engagement from a validated configuration file."""
        try:
            from wde.engagement.manager import EngagementManager

            async with _session() as session:
                record = await EngagementManager(session).create_from_file(file_path)
            return _serialize({"id": str(record.id), "name": record.name,
                               "status": record.status})
        except Exception as exc:  # noqa: BLE001
            return _tool_error(exc)

    # -- run control (same paths as the CLI; PolicyGate stays inside) --------

    @server.tool()
    async def run_status(engagement_id: str) -> str:
        """Live engagement status: control state plus the coverage summary
        (task counts by status)."""
        try:
            from wde.coverage.engine import CoverageEngine
            from wde.engagement.manager import EngagementManager

            async with _session() as session:
                record = await EngagementManager(session).get(uuid.UUID(engagement_id))
                summary = await CoverageEngine(session, uuid.UUID(engagement_id)).engagement_summary()
            return _serialize({
                "id": str(record.id), "name": record.name,
                "status": record.status, "control_state": record.control_state,
                "coverage": summary,
            })
        except Exception as exc:  # noqa: BLE001
            return _tool_error(exc)

    @server.tool()
    async def run_start(engagement_id: str, max_tasks: int | None = None) -> str:
        """Run the exploration loop for an engagement (foreground). Executes
        through the PolicyGate-gated Orchestrator — identical authorization to
        a CLI run; no bypass exists."""
        try:
            from wde.orchestrator import Orchestrator
            from wde.state.db import create_engine, create_session_factory

            engine = create_engine()
            try:
                factory = create_session_factory(engine)
                summary = await Orchestrator(
                    factory, uuid.UUID(engagement_id), max_tasks=max_tasks,
                ).run()
            finally:
                await engine.dispose()
            return _serialize({
                "executed": summary.executed, "verified": summary.verified,
                "needs_review": summary.needs_review, "blocked": summary.blocked,
                "failed": summary.failed,
                "elements_discovered": summary.elements_discovered,
                "tasks_enqueued": summary.tasks_enqueued,
                "paused": summary.paused, "stopped": summary.stopped,
                "notes": summary.notes,
            })
        except Exception as exc:  # noqa: BLE001
            return _tool_error(exc)

    @server.tool()
    async def run_control(engagement_id: str, action: str) -> str:
        """Cooperative run control: action is one of pause | stop (takes
        effect at the next task boundary). Resuming is done by run_resume."""
        try:
            if action not in {"pause", "stop"}:
                return _serialize({"error": f"unknown action: {action} "
                                            "(valid: pause, stop; resume via run_resume)"})
            from wde.engagement.manager import EngagementManager

            state = {"pause": "PAUSE_REQUESTED", "stop": "STOP_REQUESTED"}[action]
            async with _session() as session:
                await EngagementManager(session).set_control_state(
                    uuid.UUID(engagement_id), state)
            return _serialize({"requested": state})
        except Exception as exc:  # noqa: BLE001
            return _tool_error(exc)

    @server.tool()
    async def run_resume(engagement_id: str, max_tasks: int | None = None) -> str:
        """Resume a paused or interrupted engagement (SUSPECT reconciliation
        first), through the same PolicyGate-gated orchestrator as run_start."""
        try:
            from wde.orchestrator import Orchestrator
            from wde.state.db import create_engine, create_session_factory

            engine = create_engine()
            try:
                factory = create_session_factory(engine)
                summary = await Orchestrator(
                    factory, uuid.UUID(engagement_id), max_tasks=max_tasks,
                ).run(resume=True)
            finally:
                await engine.dispose()
            return _serialize({
                "resumed": True,
                "executed": summary.executed, "verified": summary.verified,
                "needs_review": summary.needs_review, "blocked": summary.blocked,
                "failed": summary.failed, "notes": summary.notes,
            })
        except Exception as exc:  # noqa: BLE001
            return _tool_error(exc)

    # -- reports + inventories -------------------------------------------------

    @server.tool()
    async def report_show(engagement_id: str, report: str) -> str:
        """Build one §14 report as JSON. `report` is one of: hierarchy,
        functionality, api, forms, business-logic, coverage, gaps, cost,
        evidence."""
        try:
            if report not in REPORT_METHODS:
                return _serialize({"error": f"unknown report: {report}",
                                   "valid": sorted(REPORT_METHODS)})
            from wde.reporting.service import ReportingService

            async with _session() as session:
                service = ReportingService(session, uuid.UUID(engagement_id))
                method = getattr(service, REPORT_METHODS[report])
                result = await method(role_names=None) if report == "business-logic" \
                    else await method()
            return _serialize(result)
        except Exception as exc:  # noqa: BLE001
            return _tool_error(exc)

    @server.tool()
    async def report_export(engagement_id: str, report: str, out_path: str,
                            fmt: str = "json") -> str:
        """Export one §14 report to a file (fmt: json | csv | html | xlsx)."""
        try:
            if report not in REPORT_METHODS:
                return _serialize({"error": f"unknown report: {report}",
                                   "valid": sorted(REPORT_METHODS)})
            from wde.reporting.exporters import export_report
            from wde.reporting.service import ReportingService

            async with _session() as session:
                service = ReportingService(session, uuid.UUID(engagement_id))
                method = getattr(service, REPORT_METHODS[report])
                result = await method(role_names=None) if report == "business-logic" \
                    else await method()
            target = Path(out_path)
            written = export_report(result, target, fmt=fmt)
            return _serialize({"written": str(written), "format": fmt})
        except Exception as exc:  # noqa: BLE001
            return _tool_error(exc)

    @server.tool()
    async def api_inventory(engagement_id: str) -> str:
        """The observed-facts API inventory (§6.5: observed endpoints and
        request examples only — nothing inferred)."""
        try:
            from wde.correlation.persistence import build_inventory

            async with _session() as session:
                result = await build_inventory(session, uuid.UUID(engagement_id))
            return _serialize(result)
        except Exception as exc:  # noqa: BLE001
            return _tool_error(exc)

    @server.tool()
    async def evidence_list(engagement_id: str) -> str:
        """The evidence manifest (types, hashes, sizes — content stays on the
        filesystem)."""
        try:
            from wde.reporting.service import ReportingService

            async with _session() as session:
                result = await ReportingService(
                    session, uuid.UUID(engagement_id)).evidence_report()
            return _serialize(result)
        except Exception as exc:  # noqa: BLE001
            return _tool_error(exc)

    # -- the brain's senses and only write path (D-049) -----------------------

    @server.tool()
    async def review_queue(engagement_id: str) -> str:
        """Tasks needing judgment (NEEDS_REVIEW / FAILED / BLOCKED / SUSPECT)
        with reasons, element context and evidence pointers. Resolve items by
        requesting targeted work via enqueue_task."""
        try:
            from wde.ai.driver import review_queue as _review_queue

            async with _session() as session:
                result = await _review_queue(session, uuid.UUID(engagement_id))
            return _serialize(result)
        except Exception as exc:  # noqa: BLE001
            return _tool_error(exc)

    @server.tool()
    async def task_exchanges(engagement_id: str, task_id: str) -> str:
        """Captured request/response pairs attributed to one task (redacted
        bodies included) — the evidence to reason about before requesting a
        retry or probe via enqueue_task."""
        try:
            from wde.ai.driver import task_exchanges as _task_exchanges

            async with _session() as session:
                result = await _task_exchanges(
                    session, session.factory, session.evidence_root,
                    uuid.UUID(engagement_id), uuid.UUID(task_id))
            return _serialize(result)
        except Exception as exc:  # noqa: BLE001
            return _tool_error(exc)

    @server.tool()
    async def enqueue_task(engagement_id: str, element_id: str, op: str,
                           reason: str, input_value: str | None = None) -> str:
        """Request ONE targeted exploration action (the AI's only write path,
        D-049): op is click|fill|select|hover|focus|upload|dropzone|drag|
        key_sweep on a known element_id; input_value overrides the fill value.
        The request becomes a dedup-keyed, PolicyGate-gated, recorded task —
        it never sends anything directly and cannot reorder or remove work."""
        try:
            from wde.ai.driver import enqueue_ai_task

            async with _session() as session:
                result = await enqueue_ai_task(
                    session, uuid.UUID(engagement_id), element_id=element_id,
                    op=op, input_value=input_value, reason=reason)
            return _serialize(result)
        except Exception as exc:  # noqa: BLE001
            return _tool_error(exc)

    @server.tool()
    async def converge(engagement_id: str, max_rounds: int = 3) -> str:
        """Drive engine+auditor rounds until the CHECKABLE stopping condition:
        no open tasks, no open audit findings, and a full round that produced
        nothing new. Never terminates on judgment; residual NEEDS_REVIEW /
        FAILED / BLOCKED items are named (gaps report) for the brain to resolve
        via review_queue + enqueue_task between rounds."""
        try:
            from wde.orchestrator import run_to_convergence

            result = await run_to_convergence(uuid.UUID(engagement_id),
                                              max_rounds=max(1, min(int(max_rounds), 10)))
            return _serialize(result)
        except Exception as exc:  # noqa: BLE001
            return _tool_error(exc)

    return server


def main() -> None:
    """stdio entry point (console script ``wde-mcp``)."""
    server = build_server()
    server.run()  # defaults to stdio transport


if __name__ == "__main__":
    main()
