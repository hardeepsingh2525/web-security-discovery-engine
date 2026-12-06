"""Typer CLI (architecture §3.2).

Commands are thin: parse, call a service, print. All engine behavior lives in
services so the CLI layer stays replaceable (TD-004).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Coroutine
from pathlib import Path
from typing import Any, TypeVar

import typer
from rich.console import Console
from rich.table import Table

from wde import __version__
from wde.engagement.config import load_spec_file
from wde.engagement.manager import EngagementManager
from wde.errors import WdeError
from wde.logging_setup import configure_logging
from wde.orchestrator import RunSummary
from wde.state.db import create_engine, create_session_factory, session_scope

app = typer.Typer(help="web-discovery-engine: evidence-driven web application discovery", no_args_is_help=True)
engagement_app = typer.Typer(help="Manage engagements")
db_app = typer.Typer(help="Database operations")
spike_app = typer.Typer(help="Element identity design spike (Phase 0)")
selftest_app = typer.Typer(help="Manual verification commands")
app.add_typer(engagement_app, name="engagement")
app.add_typer(db_app, name="db")
app.add_typer(spike_app, name="spike")
selftest_app_p = selftest_app  # exported for tests
app.add_typer(selftest_app, name="selftest")

console = Console()


_T = TypeVar("_T")


def _run(coro: Coroutine[Any, Any, _T]) -> _T:
    """Run an async service call from a sync CLI command."""
    return asyncio.run(coro)


@engagement_app.command("create")
def engagement_create(file: Path = typer.Option(..., "--file", help="Engagement YAML/JSON file")) -> None:
    """Create an engagement from a configuration file."""

    async def _create() -> str:
        configure_logging(json_mode=True)
        engine = create_engine()
        try:
            factory = create_session_factory(engine)
            async with session_scope(factory) as session:
                record = await EngagementManager(session).create_from_file(str(file))
                return str(record.id)
        finally:
            await engine.dispose()

    engagement_id = _run(_create())
    console.print(f"[green]Engagement created:[/green] {engagement_id}")


@engagement_app.command("list")
def engagement_list() -> None:
    """List engagements."""

    async def _list():
        configure_logging(json_mode=True)
        engine = create_engine()
        try:
            factory = create_session_factory(engine)
            async with session_scope(factory) as session:
                records = await EngagementManager(session).list_all()
                return records
        finally:
            await engine.dispose()

    records = _run(_list())
    table = Table(title="Engagements")
    for column in ("id", "name", "target", "profile", "side-effects", "status", "control"):
        table.add_column(column)
    for r in records:
        table.add_row(
            str(r.id), r.name, r.target_url, r.execution_profile, r.external_side_effects,
            r.status, r.control_state,
        )
    console.print(table)


@engagement_app.command("show")
def engagement_show(engagement_id: str) -> None:
    """Show one engagement."""

    async def _show():
        configure_logging(json_mode=True)
        engine = create_engine()
        try:
            factory = create_session_factory(engine)
            async with session_scope(factory) as session:
                record = await EngagementManager(session).get(uuid.UUID(engagement_id))
                return record
        finally:
            await engine.dispose()

    r = _run(_show())
    console.print(f"name: {r.name}\nid: {r.id}\ntarget: {r.target_url}\nprofile: {r.execution_profile}")
    console.print(f"side-effects: {r.external_side_effects}\nstatus: {r.status}\ncontrol: {r.control_state}")
    console.print("authorization:", r.authorization_ack)


@engagement_app.command("validate")
def engagement_validate(file: Path = typer.Option(..., "--file")) -> None:
    """Validate an engagement file without creating it."""
    try:
        spec = load_spec_file(str(file))
        console.print(f"[green]Valid:[/green] {spec.engagement.name} "
                      f"(profile={spec.execution.profile}, roles={len(spec.roles)})")
    except WdeError as exc:
        console.print(f"[red]Invalid:[/red] {exc.message}")
        raise typer.Exit(code=2) from exc


@db_app.command("upgrade")
def db_upgrade() -> None:
    """Apply database migrations to head."""
    from alembic import command
    from alembic.config import Config

    configure_logging(json_mode=True)
    alembic_cfg = Config("alembic.ini")
    command.upgrade(alembic_cfg, "head")
    console.print("[green]Database upgraded to head.[/green]")


@selftest_app.command("browser")
def selftest_browser() -> None:
    """Launch Chromium, navigate to example.com, capture a screenshot into the evidence store."""

    async def _run_browser() -> str:
        from wde.browser.driver import ChromiumDriver
        from wde.browser.rate_limit import RateLimiter

        driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
        await driver.start({"headless": True, "locale": "en-US"})
        handle = await driver.context_for(role=None)
        try:
            await driver.navigate(handle, "https://example.com")
            title = await handle.page.title()
            screenshot = await driver.screenshot(handle)
            console.print(f"navigated, title={title!r}, screenshot={len(screenshot)} bytes")
            return title
        finally:
            await driver.shutdown()

    title = _run(_run_browser())
    console.print(f"[green]Browser self-test passed.[/green] (title={title!r})")


@spike_app.command("identity")
def spike_identity(
    url: str = typer.Option(None, "--url", help="Fixture URL; defaults to the built-in fixture server"),
    out: Path = typer.Option(Path("docs/spike"), "--out", help="Directory for the spike report"),
) -> None:
    """Run the element-identity design spike (Phase 0 acceptance criterion)."""
    from wde.identity.spike import run_spike_default

    report_path = _run(run_spike_default(url=url, out_dir=str(out)))
    console.print(f"[green]Spike complete.[/green] Report: {report_path}")


@app.command("run")
def run(engagement_id: str, max_tasks: int = typer.Option(None, "--max-tasks")) -> None:
    """Run the exploration loop for an engagement (foreground)."""

    async def _run_engagement() -> RunSummary:
        configure_logging(json_mode=True)
        engine = create_engine()
        try:
            factory = create_session_factory(engine)
            from wde.orchestrator import Orchestrator

            orchestrator = Orchestrator(
                factory, uuid.UUID(engagement_id), max_tasks=max_tasks,
                evidence_root=str(Path(".test-evidence")),
            )
            return await orchestrator.run()
        finally:
            await engine.dispose()

    summary = _run(_run_engagement())
    console.print(f"executed={summary.executed} verified={summary.verified} "
                  f"needs_review={summary.needs_review} blocked={summary.blocked} failed={summary.failed}")
    console.print(f"discovered={summary.elements_discovered} enqueued={summary.tasks_enqueued} "
                  f"paused={summary.paused} stopped={summary.stopped}")
    for note in summary.notes:
        console.print(f"note: {note}")


@app.command("resume")
def resume(engagement_id: str, max_tasks: int = typer.Option(None, "--max-tasks")) -> None:
    """Resume a paused or interrupted engagement (SUSPECT reconciliation first)."""

    async def _resume_engagement() -> RunSummary:
        configure_logging(json_mode=True)
        engine = create_engine()
        try:
            factory = create_session_factory(engine)
            from wde.orchestrator import Orchestrator

            orchestrator = Orchestrator(factory, uuid.UUID(engagement_id), max_tasks=max_tasks)
            return await orchestrator.run(resume=True)
        finally:
            await engine.dispose()

    summary = _run(_resume_engagement())
    console.print(f"resumed: executed={summary.executed} verified={summary.verified} "
                  f"needs_review={summary.needs_review} blocked={summary.blocked}")
    for note in summary.notes:
        console.print(f"note: {note}")


@app.command("converge")
def converge(engagement_id: str,
             max_rounds: int = typer.Option(3, "--max-rounds", help="Loop cap (D-049)")) -> None:
    """Run engine+auditor rounds until the checkable stopping condition holds:
    no open tasks, no open audit findings, and a full round that changed
    nothing. Residual NEEDS_REVIEW/FAILED/BLOCKED items are named, never
    silently accepted as covered."""

    async def _converge() -> dict:
        configure_logging(json_mode=True)
        from wde.orchestrator import run_to_convergence

        return await run_to_convergence(uuid.UUID(engagement_id), max_rounds=max_rounds)

    result = _run(_converge())
    for r in result["rounds"]:
        console.print(f"round {r['round']}: executed={r['executed']} "
                      f"enqueued={r['tasks_enqueued']} open={r['state']['open_tasks']} "
                      f"audit_open={r['state']['open_audit_findings']}")
    console.print(f"converged={result['converged']} "
                  f"review_items(residual)={result['final_state']['review_items']}")
    console.print("residuals: wde report show gaps --engagement <id>")


def _set_control(engagement_id: str, control_state: str) -> None:
    async def _set():
        engine = create_engine()
        try:
            factory = create_session_factory(engine)
            async with session_scope(factory) as session:
                await EngagementManager(session).set_control_state(uuid.UUID(engagement_id), control_state)
        finally:
            await engine.dispose()

    _run(_set())
    console.print(f"[green]{control_state} requested.[/green]")


@app.command("pause")
def pause(engagement_id: str) -> None:
    """Request a cooperative pause at the next task boundary."""
    _set_control(engagement_id, "PAUSE_REQUESTED")


@app.command("stop")
def stop(engagement_id: str) -> None:
    """Request a cooperative stop at the next task boundary."""
    _set_control(engagement_id, "STOP_REQUESTED")


@app.command("status")
def status(engagement_id: str) -> None:
    """Live engagement status from the database."""

    async def _status():
        engine = create_engine()
        try:
            factory = create_session_factory(engine)
            async with session_scope(factory) as session:
                from wde.coverage.engine import CoverageEngine

                record = await EngagementManager(session).get(uuid.UUID(engagement_id))
                summary = await CoverageEngine(session, uuid.UUID(engagement_id)).engagement_summary()
                return record, summary
        finally:
            await engine.dispose()

    record, summary = _run(_status())
    console.print(f"name={record.name} status={record.status} control={record.control_state}")
    console.print(summary)


report_app = typer.Typer(help="§14 engagement reports (JSON canonical; CSV/HTML/XLSX projections)")
app.add_typer(report_app, name="report")

_REPORTS = {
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


def _build_report(report_name: str, engagement_id: uuid.UUID):
    async def _build():
        engine = create_engine()
        try:
            factory = create_session_factory(engine)
            async with session_scope(factory) as session:
                from wde.reporting.service import ReportingService

                service = ReportingService(session, engagement_id)
                method = getattr(service, _REPORTS[report_name])
                return await method(role_names=None) if report_name == "business-logic" \
                    else await method()
        finally:
            await engine.dispose()

    return _run(_build())


def _write_export(report: dict, fmt: str, out: Path | None) -> Path:
    from wde.reporting.exporters import export_report

    target = out or Path(f"{report.get('report', 'report')}-{uuid.uuid4().hex[:8]}.{fmt}")
    return export_report(report, target, fmt=fmt)


@report_app.command("show")
def report_show(name: str = typer.Argument(..., help=f"one of: {', '.join(_REPORTS)}"),
                engagement_id: str = typer.Option(..., "--engagement")) -> None:
    """Print a §14 report to the terminal (JSON)."""
    if name not in _REPORTS:
        console.print(f"[red]unknown report[/red] {name}; valid: {', '.join(_REPORTS)}")
        raise typer.Exit(code=2)
    report = _build_report(name, uuid.UUID(engagement_id))
    import json as _json

    console.print(_json.dumps(report, indent=2, default=str))


@report_app.command("export")
def report_export(name: str = typer.Argument(...),
                  engagement_id: str = typer.Option(..., "--engagement"),
                  fmt: str = typer.Option("json", "--format"),
                  out: Path = typer.Option(None, "--out")) -> None:
    """Export a §14 report to a file (json | csv | html | xlsx)."""
    if name not in _REPORTS:
        console.print(f"[red]unknown report[/red] {name}")
        raise typer.Exit(code=2)
    report = _build_report(name, uuid.UUID(engagement_id))
    from wde.reporting.exporters import export_report

    written = export_report(report, out or Path(f"{name}.{fmt}"), fmt=fmt)
    console.print(f"[green]Exported:[/green] {written}")


@report_app.command("compare")
def report_compare(engagement_ids: str = typer.Option(..., "--engagements",
                    help="comma-separated engagement ids (2+)")) -> None:
    """Compare coverage across engagements (§14)."""
    ids = [uuid.UUID(part.strip()) for part in engagement_ids.split(",") if part.strip()]
    if len(ids) < 2:
        console.print("[red]provide at least two engagement ids[/red]")
        raise typer.Exit(code=2)

    async def _compare() -> dict:
        engine = create_engine()
        try:
            factory = create_session_factory(engine)
            async with session_scope(factory) as session:
                from wde.reporting.service import ReportingService

                service = ReportingService(session, ids[0])
                return await service.engagement_comparison(ids[1:])
        finally:
            await engine.dispose()

    comparison = _run(_compare())
    table = Table(title="Engagement comparison")
    for column in ("engagement", "name", "status", "completion", "elements", "endpoints"):
        table.add_column(column)
    for row in comparison["rows"]:
        table.add_row(
            row["engagement_id"][:8], row["name"], row["status"], row["completion"],
            str(row["discovered_elements"]), str(row["total_endpoints"]),
        )
    console.print(table)


evidence_app = typer.Typer(help="Evidence manifest operations")
app.add_typer(evidence_app, name="evidence")


@evidence_app.command("list")
def evidence_list(engagement_id: str) -> None:
    """List the evidence manifest for an engagement."""
    async def _list():
        engine = create_engine()
        try:
            factory = create_session_factory(engine)
            async with session_scope(factory) as session:
                from wde.reporting.service import ReportingService

                return await ReportingService(session, uuid.UUID(engagement_id)).evidence_report()
        finally:
            await engine.dispose()

    report = _run(_list())
    table = Table(title=f"Evidence manifest ({report['meta']['total']} entries)")
    for column in ("id", "type", "sha256", "size"):
        table.add_column(column)
    for row in report["rows"]:
        table.add_row(row["id"][:8], row["type"], row["sha256"][:16], str(row["size_bytes"]))
    console.print(table)


@evidence_app.command("prune")
def evidence_prune(engagement_id: str,
                   types: str = typer.Option("screenshots,bodies", "--types",
                                             help="evidence types to prune (D-016)")) -> None:
    """Prune evidence files after export (manifest + hashes always retained)."""

    async def _prune() -> int:
        engine = create_engine()
        try:
            factory = create_session_factory(engine)
            async with session_scope(factory):
                import os

                from wde.evidence.store import EvidenceStore

                root = os.environ.get("WDE_EVIDENCE_ROOT", "./evidence")
                store = EvidenceStore(Path(root), factory, uuid.UUID(engagement_id))
                return await store.prune([t.strip() for t in types.split(",") if t.strip()])
        finally:
            await engine.dispose()

    removed = _run(_prune())
    console.print(f"[green]Pruned {removed} evidence files[/green] (manifest retained)")


@app.command("api-export")
def api_export(engagement_id: str, out: Path = typer.Option(None, "--out", help="Output JSON file")) -> None:
    """Export the §6.5 API inventory (JSON canonical, observed facts only)."""

    async def _export() -> dict:
        configure_logging(json_mode=True)
        engine = create_engine()
        try:
            factory = create_session_factory(engine)
            async with session_scope(factory) as session:
                from wde.correlation.persistence import build_inventory

                return await build_inventory(session, uuid.UUID(engagement_id))
        finally:
            await engine.dispose()

    import json as _json

    inventory = _run(_export())
    target = out or Path(f"api-inventory-{engagement_id[:8]}.json")
    target.write_text(_json.dumps(inventory, indent=2), encoding="utf-8")
    console.print(f"[green]Inventory exported:[/green] {target} "
                  f"({inventory['total_endpoints']} endpoints, {inventory['total_observations']} observations)")


@app.command("version")
def version() -> None:
    """Print the engine version."""
    console.print(f"web-discovery-engine {__version__}")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
