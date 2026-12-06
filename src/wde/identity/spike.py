"""Element identity design spike (Phase 0 acceptance criterion, D-004).

Runs the three fingerprint schemes against the fixture application across four
scenarios — the three mandated by plan.md §16 Phase 0 (re-render,
navigation away-and-back, modal close-reopen) plus a data-change scenario used
as the pre-registered tie-break — and writes a JSON + markdown report.

The fixture server is started automatically for the built-in fixture.
"""

from __future__ import annotations

import datetime as dt
import functools
import http.server
import json
import socketserver
import threading
from pathlib import Path
from typing import Any, cast

from playwright.async_api import async_playwright

from wde.identity.extractor import extract_interactive_elements
from wde.identity.schemes import SCHEMES, collisions, stability

FIXTURE_DIR = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "spike_app"
STABILITY_THRESHOLD = 0.95

SCENARIO_LABELS = {
    "re_render": "Re-render (framework-style innerHTML replace, new random classes)",
    "navigation": "Navigate away and back (SPA route change)",
    "modal_reopen": "Modal close and reopen (form rebuilt on each open)",
    "data_change": "Record data change (row text edited; pre-registered tie-break)",
}


class FixtureServer:
    """Threaded static file server for the fixture application."""

    def __init__(self, directory: Path, port: int = 0) -> None:
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(directory))
        self._httpd = socketserver.TCPServer(("127.0.0.1", port), handler)
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/index.html"

    def __enter__(self) -> FixtureServer:
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


async def _snap(page, locator_selector: str | None = None) -> list[dict]:
    await page.wait_for_selector("[data-spike-id]", state="attached")
    await page.wait_for_timeout(150)
    return await extract_interactive_elements(page)


async def run_spike(url: str, out_dir: str | Path) -> Path:
    """Execute all scenarios and write the comparison report. Returns report path."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.goto(url)
        await page.wait_for_selector("[data-spike-id]")

        snapshots: dict[str, list[dict]] = {}

        # t0: initial list view
        snapshots["t0_list"] = await _snap(page)

        # Scenario 1: framework-style re-render (identical content, new random classes)
        await page.click('[data-spike-id="btn-rerender"]')
        await page.wait_for_timeout(250)
        snapshots["t1_rerender"] = await _snap(page)

        # Scenario 2: navigate away and back (SPA route change)
        await page.click('[data-spike-id="nav-detail"]')
        await page.wait_for_timeout(250)
        snapshots["t2_detail"] = await _snap(page)
        await page.click('[data-spike-id="nav-list"]')
        await page.wait_for_timeout(250)
        snapshots["t3_list_back"] = await _snap(page)

        # Scenario 3: modal close and reopen (form markup rebuilt each open)
        await page.click('[data-spike-id="btn-create"]')
        await page.wait_for_timeout(250)
        snapshots["t4_modal_open1"] = await _snap(page)
        await page.click('[data-spike-id="modal-cancel"]')
        await page.wait_for_timeout(250)
        await page.click('[data-spike-id="btn-create"]')
        await page.wait_for_timeout(250)
        snapshots["t5_modal_open2"] = await _snap(page)
        await page.click('[data-spike-id="modal-cancel"]')
        await page.wait_for_timeout(250)

        # Scenario 4 (tie-break): change record data in a row, identity must hold
        await page.click('[data-spike-id="btn-rename-row1"]')
        await page.wait_for_timeout(250)
        snapshots["t6_data_change"] = await _snap(page)

        await browser.close()

    scenario_pairs: dict[str, tuple[str, str]] = {
        "re_render": ("t0_list", "t1_rerender"),
        "navigation": ("t1_rerender", "t3_list_back"),
        "modal_reopen": ("t4_modal_open1", "t5_modal_open2"),
        "data_change": ("t0_list", "t6_data_change"),
    }

    results: dict[str, Any] = {
        "generated_at": dt.datetime.now(dt.UTC).isoformat(), "url": url, "schemes": {},
    }
    for scheme in SCHEMES:
        scheme_result: dict[str, Any] = {"stability": {}, "collisions": {}}
        for scenario, (before_key, after_key) in scenario_pairs.items():
            scheme_result["stability"][scenario] = stability(
                snapshots[before_key], snapshots[after_key], scheme
            )
        for snap_name, snap in snapshots.items():
            scheme_result["collisions"][snap_name] = collisions(snap, scheme)
        mandated = ["re_render", "navigation", "modal_reopen"]
        eligible = all(
            (scheme_result["stability"][s]["rate"] or 0.0) >= STABILITY_THRESHOLD for s in mandated
        )
        scheme_result["eligible"] = eligible
        scheme_result["total_merged_ids"] = sum(
            len(c["merged_element_ids"]) for c in scheme_result["collisions"].values()
        )
        scheme_result["data_change_rate"] = scheme_result["stability"]["data_change"]["rate"]
        results["schemes"][scheme] = scheme_result


    selected, selection_note = _select_scheme(
        {s: results["schemes"][s] for s in SCHEMES}
    )
    results["selected"] = selected
    results["selection_note"] = selection_note

    json_path = out / "identity_spike_results.json"
    json_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    md_path = out / "identity_spike_report.md"
    md_path.write_text(_render_markdown(results, scenario_pairs), encoding="utf-8")
    return md_path


def _select_scheme(
    scheme_stats: dict[str, dict[str, Any]],
) -> tuple[str | None, str]:
    """Pre-registered selection rule (D-042 documented in the module docstring)."""
    eligible = [s for s in SCHEMES if scheme_stats[s]["eligible"]]
    if not eligible:
        return None, "No scheme met the mandated stability threshold; investigate before Phase 2."
    fewest = min(cast(int, scheme_stats[s]["total_merged_ids"]) for s in eligible)
    tied = [s for s in eligible
            if cast(int, scheme_stats[s]["total_merged_ids"]) == fewest]
    if len(tied) == 1:
        return tied[0], "Selected on fewest collisions among eligible schemes."
    # tie-break: context that mutates with record data loses
    best_dc = max((cast(float, scheme_stats[s]["data_change_rate"]) or 0.0) for s in tied)
    winners = [s for s in tied
               if (cast(float, scheme_stats[s]["data_change_rate"]) or 0.0) == best_dc]
    return winners[0], (
        "Collision tie broken on the data-change scenario: context that mutates "
        "with record data cannot be a stable identity."
    )


def _render_markdown(results: dict, scenario_pairs: dict) -> str:
    lines = [
        "# Element Identity Design Spike — Results",
        "",
        f"Generated: {results['generated_at']}",
        f"Fixture: {results['url']}",
        "",
        "## Stability by scenario (share of matched ground-truth elements keeping the same hash)",
        "",
        "| Scheme | " + " | ".join(SCENARIO_LABELS[s] for s in scenario_pairs) + " |",
        "|---|" + "---|" * len(scenario_pairs),
    ]
    for scheme in SCHEMES:
        r = results["schemes"][scheme]
        cells = []
        for scenario in scenario_pairs:
            st = r["stability"][scenario]
            cells.append(f"{st['rate'] if st['rate'] is not None else 'n/a'} ({st['stable']}/{st['common']})")
        lines.append(f"| {scheme} | " + " | ".join(cells) + " |")

    lines += [
        "",
        "## Collisions (merged ground-truth identities per snapshot)",
        "",
    ]
    snapshot_names = list(next(iter(results["schemes"].values()))["collisions"].keys())
    lines.append("| Scheme | " + " | ".join(snapshot_names) + " | total merged ids |")
    lines.append("|---|" + "---|" * (len(snapshot_names) + 1))
    for scheme in SCHEMES:
        r = results["schemes"][scheme]
        cells = [str(r["collisions"][k]["merged_hash_groups"]) for k in snapshot_names]
        lines.append(f"| {scheme} | " + " | ".join(cells) + f" | {r['total_merged_ids']} |")

    lines += [
        "",
        f"**Selected scheme:** `{results['selected']}`",
        "",
        f"**Selection rule (pre-registered):** stability ≥ {STABILITY_THRESHOLD} on the three mandated "
        "scenarios; among eligible, fewest collisions; ties broken on the data-change scenario.",
        "",
        f"**Rationale:** {results['selection_note']}",
        "",
    ]
    return "\n".join(lines)


async def run_spike_default(url: str | None, out_dir: str) -> Path:
    """Run the spike against the built-in fixture (or an explicit URL)."""
    if url:
        return await run_spike(url, out_dir)
    if not FIXTURE_DIR.exists():
        raise FileNotFoundError(f"Fixture application not found at {FIXTURE_DIR}")
    with FixtureServer(FIXTURE_DIR) as server:
        return await run_spike(server.url, out_dir)
