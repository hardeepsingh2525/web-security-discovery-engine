"""MutationWatcher (C5, D-020): DOM change detection with coalescing.

The browser-side observer buffers change *signatures* up to a per-page budget
and flags exhaustion instead of growing without bound. The Python side waits
for a quiet period (debounce) before declaring a rescan-worthy change, tracks
per-page rescan count against the configured budget, and dedups identical
change signatures so repeating mutations do not retrigger scans.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field

from playwright.async_api import Page

from wde.logging_setup import get_logger

log = get_logger(__name__)

INSTALL_SCRIPT = """
(budget) => {
  if (window.__wdeMutations) return;
  window.__wdeMutations = { buffer: [], total: 0, budget: budget, exhausted: false };
  const observer = new MutationObserver((mutations) => {
    for (const m of mutations) {
      window.__wdeMutations.total += 1;
      if (window.__wdeMutations.buffer.length < window.__wdeMutations.budget) {
        window.__wdeMutations.buffer.push({
          added: m.addedNodes.length,
          removed: m.removedNodes.length,
          attribute: (m.attributeName || ''),
          ts: Date.now(),
        });
      } else {
        window.__wdeMutations.exhausted = true;
      }
    }
  });
  observer.observe(document.documentElement, { childList: true, subtree: true, attributes: true });
}
"""

DRAIN_SCRIPT = """
() => {
  const m = window.__wdeMutations || { buffer: [], total: 0, exhausted: false };
  const snapshot = { buffer: m.buffer.slice(), total: m.total, exhausted: m.exhausted };
  window.__wdeMutations.buffer = [];
  return snapshot;
}
"""


@dataclass
class MutationReport:
    drained: list[dict] = field(default_factory=list)
    total_observed: int = 0
    budget_exhausted: bool = False
    rescan_triggered: bool = False
    signature: str = ""
    page_id: str = field(default_factory=lambda: str(uuid.uuid4()))


class MutationWatcher:
    """Per-page watcher with debounce + per-page rescan budget (D-020)."""

    def __init__(self, *, debounce_ms: int = 800, max_per_page: int = 12, poll_interval_ms: int = 100) -> None:
        self.debounce_ms = debounce_ms
        self.max_per_page = max_per_page
        self.poll_interval_ms = poll_interval_ms
        self._rescan_count = 0
        self._last_signature = ""

    async def install(self, page: Page) -> None:
        await page.evaluate(INSTALL_SCRIPT, self.max_per_page)

    async def wait_for_changes(self, page: Page, *, timeout_ms: int = 5000) -> MutationReport:
        """Wait for mutations to appear, then for the buffer to go quiet (debounce)."""
        deadline = asyncio.get_event_loop().time() + timeout_ms / 1000
        last_len = -1
        last_change_at = asyncio.get_event_loop().time()
        while asyncio.get_event_loop().time() < deadline:
            state = await page.evaluate(
                "() => ({ len: (window.__wdeMutations || {buffer: []}).buffer.length,"
                " total: (window.__wdeMutations || {total: 0}).total,"
                " exhausted: (window.__wdeMutations || {exhausted: false}).exhausted })"
            )
            if state["len"] != last_len:
                last_len = state["len"]
                last_change_at = asyncio.get_event_loop().time()
            elif state["len"] > 0 and (asyncio.get_event_loop().time() - last_change_at) * 1000 >= self.debounce_ms:
                break
            if state["total"] == 0 and state["len"] == 0 and last_len == 0:
                await asyncio.sleep(self.poll_interval_ms / 1000)
                continue
            await asyncio.sleep(self.poll_interval_ms / 1000)

        drained_state = await page.evaluate(DRAIN_SCRIPT)
        report = MutationReport(
            drained=drained_state.get("buffer", []),
            total_observed=drained_state.get("total", 0),
            budget_exhausted=drained_state.get("exhausted", False),
            signature=_signature(drained_state.get("buffer", [])),
        )
        allowed = (
            bool(report.drained)
            and not report.budget_exhausted
            and self._rescan_count < self.max_per_page
            and report.signature != self._last_signature
        )
        if allowed:
            self._rescan_count += 1
            self._last_signature = report.signature
        report.rescan_triggered = allowed
        if report.budget_exhausted:
            log.warning("discovery.mutation_budget_exhausted", rescan_count=self._rescan_count)
        return report

    @property
    def rescan_count(self) -> int:
        return self._rescan_count


def _signature(drained: list[dict]) -> str:
    import hashlib
    import json

    canonical = json.dumps(drained, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]
