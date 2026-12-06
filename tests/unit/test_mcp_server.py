"""MCP server (NFR-8/D-040) — thin-adapter discipline.

The server must expose exactly the approved tool surface, delegate to the same
services as the CLI, and never bypass PolicyGate (run tools go through the
Orchestrator, which is the only execution path).
"""

from __future__ import annotations

import json

import pytest

from wde.mcp_server import REPORT_METHODS, SERVER_NAME, build_server

MCP_AVAILABLE = True
try:  # lazy dependency guard: the engine never requires mcp
    import mcp  # noqa: F401
except ModuleNotFoundError:  # pragma: no cover
    MCP_AVAILABLE = False

pytestmark = pytest.mark.skipif(not MCP_AVAILABLE, reason="mcp package not installed")

EXPECTED_TOOLS = {
    "engagement_list", "engagement_show", "engagement_validate", "engagement_create",
    "run_status", "run_start", "run_control", "run_resume",
    "report_show", "report_export", "api_inventory", "evidence_list",
    "review_queue", "task_exchanges", "enqueue_task", "converge",
}


def test_tool_surface_matches_approved_set() -> None:
    server = build_server()
    tools = {t.name for t in _run(server.list_tools())}
    assert tools == EXPECTED_TOOLS, f"tool drift: {tools ^ EXPECTED_TOOLS}"


def test_server_identity() -> None:
    server = build_server()
    assert server.name == SERVER_NAME


def test_report_names_match_cli_set() -> None:
    from wde.cli.app import _REPORTS  # the CLI's report registry

    assert set(REPORT_METHODS) == set(_REPORTS), "MCP report surface drifted from the CLI"
    assert REPORT_METHODS == _REPORTS


def test_run_tools_docstrings_declare_policygate_path() -> None:
    """D-040: the run tools must document that execution stays inside the
    PolicyGate-gated orchestrator (the adapter has no execution primitive)."""
    import asyncio

    server = build_server()
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    assert "PolicyGate" in (tools["run_start"].description or "")
    assert "PolicyGate" in (tools["run_resume"].description or "")


def _run(awaitable):
    import asyncio

    return asyncio.run(awaitable)


async def _call(server, name: str, arguments: dict) -> dict:
    result = await server.call_tool(name, arguments)
    assert result.is_error is not True, f"{name} errored: {result.content}"
    text = result.content[0].text
    return json.loads(text)
