"""ScrollingEngine (plan.md Module G, architecture §5.10).

G1 progressive main-document scrolling with overlapping scan regions
(scroll step < viewport height), rescanning discovery at every step.
G2 nested scroll-container discovery (computed overflow + scroll dimensions),
each container getting its own exploration record and its own inner loop.
G3 lazy-load / infinite-scroll / virtualized handling: the loop scrolls to
the document bottom and only concludes there after ``stabilize_passes``
scan rounds with no new elements (arrivals that land just after the bottom
are caught; the union of every scan position is kept, never just the final
viewport). Mid-page "no new elements" steps do NOT stop the loop — empty
steps are normal between sparse sections.
G4 accurate completion: ``exhausted`` (bottom reached and stabilized there),
``limited`` (iteration cap hit first), ``partial`` (scroll progress stalled
before the bottom — the document refused to advance, e.g. scroll hijacking).
``partial`` is a first-class outcome, never silently reported as complete.

Cost discipline: per-scroll-step passes run DOM-only (cheap); a full scan
(DOM + a11y + visual) runs once on the final position. Rationale: the
accessibility surface at intermediate scroll positions is the same document;
per-step CDP sessions add seconds per page for no recall gain.

Pagination is *detected* here (report only); traversal is a Phase 4 planning
concern.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from playwright.async_api import Page

from wde.discovery.engine import DiscoveryEngine, PageDiscovery
from wde.discovery.reconcile import DiscoveredElement, reconcile
from wde.discovery.sources import element_identity
from wde.logging_setup import get_logger
from wde.scrolling.pagination import is_paginator

log = get_logger(__name__)

STATUS_EXHAUSTED = "exhausted"
STATUS_PARTIAL = "partial"
STATUS_LIMITED = "limited"

METRICS_SCRIPT = """
() => ({
  scrollY: window.scrollY,
  innerHeight: window.innerHeight,
  scrollHeight: document.documentElement.scrollHeight,
})
"""

CONTAINER_DETECT_SCRIPT = """
() => {
  const hits = [];
  for (const el of Array.from(document.querySelectorAll('*'))) {
    const style = getComputedStyle(el);
    const overflowY = style.overflowY + style.overflow;
    if (!(overflowY.includes('auto') || overflowY.includes('scroll'))) continue;
    if (el.scrollHeight <= el.clientHeight + 4) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    if (el.clientHeight < 80) continue;               // ignore tiny scroll areas
    if (el === document.documentElement || el === document.body) continue;
    // tag for exact relocation from Python (instrumentation marker, same
    // pattern as the event listeners); removed after exploration
    const idx = hits.length;
    el.setAttribute('data-wde-container', String(idx));
    hits.push(el);
  }
  const observations = window.__wdeExtract(hits);
  return observations.map((obs, k) => ({ index: k, observation: obs }));
}
"""

CONTAINER_METRICS_SCRIPT = """
(el) => ({ scrollTop: el.scrollTop, clientHeight: el.clientHeight, scrollHeight: el.scrollHeight })
"""

CONTAINER_SCROLL_SCRIPT = """
(el, amount) => { el.scrollTop += amount; return el.scrollTop; }
"""


def decide_status(
    *,
    reached_bottom: bool,
    iterations: int,
    max_scrolls: int,
    scrollable: bool,
    stabilized: bool,
    stalled: bool = False,
) -> tuple[str, str | None]:
    """Pure completion decision (G4). Returns (status, reason | None).

    ``stabilized`` means the bottom-stabilization rounds completed; ``stalled``
    means the scroll position stopped advancing before the bottom.
    """
    if not scrollable:
        return STATUS_EXHAUSTED, None  # nothing below the fold at all
    if reached_bottom and stabilized:
        return STATUS_EXHAUSTED, None
    if iterations >= max_scrolls:
        return STATUS_LIMITED, "max scroll iterations reached before document bottom"
    if stalled:
        return STATUS_PARTIAL, "scroll position stopped advancing before the document bottom"
    return STATUS_PARTIAL, "content stopped loading before the document bottom"


@dataclass
class ContainerRecord:
    container_identity: str
    container_tag: str
    elements_found: int
    scroll_iterations: int
    scroll_status: str


@dataclass
class ScrollReport:
    scroll_status: str = "not_scrolled"
    scroll_iterations: int = 0
    elements_first_pass: int = 0
    elements_total: int = 0
    new_elements_after_scroll: int = 0
    stabilization_rounds_at_bottom: int = 0
    containers: list[ContainerRecord] = field(default_factory=list)
    paginators: list[str] = field(default_factory=list)  # identity hashes
    limited_reason: str | None = None


class ScrollingEngine:
    def __init__(
        self,
        discovery: DiscoveryEngine,
        *,
        max_scrolls: int = 40,
        scroll_step_ratio: float = 0.7,
        stabilize_passes: int = 2,
        settle_ms: int = 350,
        max_containers: int = 5,
        stall_limit: int = 3,
    ) -> None:
        self._discovery = discovery
        self._max_scrolls = max_scrolls
        self._step_ratio = scroll_step_ratio
        self._stabilize_passes = stabilize_passes
        self._settle_ms = settle_ms
        self._max_containers = max_containers
        self._stall_limit = stall_limit

    async def explore_page(self, page: Page) -> tuple[PageDiscovery, ScrollReport]:
        """Full-page exploration of the current document (G1–G4)."""
        report = ScrollReport()

        # pass 0: full scan at the top (the authoritative multi-source scan)
        await self._scroll_top(page)
        merged = await self._discovery.scan(page)
        report.elements_first_pass = len(merged.elements)

        # G1: progressive main-document scrolling, DOM-only per step
        seen: dict[str, DiscoveredElement] = {}
        self._collect(merged, seen)
        iterations, bottom_rounds, stalls, reached_bottom = 0, 0, 0, False
        stalled = False
        while iterations < self._max_scrolls:
            metrics = await page.evaluate(METRICS_SCRIPT)
            if metrics["scrollHeight"] <= metrics["innerHeight"] + 2:
                reached_bottom, bottom_rounds = True, self._stabilize_passes  # not scrollable
                break
            before_y = metrics["scrollY"]
            await page.evaluate(
                "(s) => window.scrollBy(0, s)", metrics["innerHeight"] * self._step_ratio
            )
            iterations += 1
            await asyncio.sleep(self._settle_ms / 1000)

            pass_discovery = await self._discovery.scan(page, dom_only=True)
            new = self._collect(pass_discovery, seen)
            metrics = await page.evaluate(METRICS_SCRIPT)
            at_bottom = metrics["scrollY"] + metrics["innerHeight"] >= metrics["scrollHeight"] - 2

            if metrics["scrollY"] <= before_y:  # scroll refused to advance
                stalls += 1
            else:
                stalls = 0
            if stalls >= self._stall_limit:
                stalled = True
                break

            if at_bottom:
                bottom_rounds = bottom_rounds + 1 if new == 0 else 0
                if bottom_rounds >= self._stabilize_passes:
                    reached_bottom = True
                    bottom_rounds = self._stabilize_passes
                    break
            else:
                bottom_rounds = 0

        status, reason = decide_status(
            reached_bottom=reached_bottom,
            iterations=iterations,
            max_scrolls=self._max_scrolls,
            scrollable=True,
            stabilized=bottom_rounds >= self._stabilize_passes,
            stalled=stalled,
        )
        report.scroll_status = status
        report.scroll_iterations = iterations
        report.limited_reason = reason
        report.stabilization_rounds_at_bottom = bottom_rounds

        # final full scan at the final position (authoritative multi-source pass)
        final = await self._discovery.scan(page)
        self._collect(final, seen)

        # G2: nested scroll containers, each with its own exploration record
        report.containers = await self._explore_containers(page, seen)

        # pagination detection among everything seen
        all_elements = list(seen.values())
        report.paginators = [e.identity_hash for e in all_elements if is_paginator(e.observation)]

        merged = self._merged_discovery(merged, final, seen)
        report.elements_total = len(seen)
        report.new_elements_after_scroll = max(0, len(seen) - report.elements_first_pass)
        merged.mutations = final.mutations
        merged.visual_report = final.visual_report
        log.info(
            "scrolling.explored",
            status=report.scroll_status,
            iterations=report.scroll_iterations,
            elements=report.elements_total,
            containers=len(report.containers),
            paginators=len(report.paginators),
        )
        return merged, report

    # -- internals -------------------------------------------------------------

    def _collect(self, discovery: PageDiscovery, seen: dict[str, DiscoveredElement]) -> int:
        """Merge a pass into ``seen`` by identity; returns how many were new."""
        new = 0
        for element in discovery.elements:
            key = element.identity_hash + "|" + element.element_key
            existing = seen.get(key)
            if existing is None:
                seen[key] = element
                new += 1
            else:
                existing.sources |= element.sources
        return new

    def _merged_discovery(
        self, base: PageDiscovery, final: PageDiscovery, seen: dict[str, DiscoveredElement]
    ) -> PageDiscovery:
        observations = [(e.observation, src) for e in seen.values() for src in e.sources]
        elements = reconcile(observations)
        base.elements = elements
        base.state_fingerprint = final.state_fingerprint
        base.page_summary = final.page_summary
        base.events = sorted(base.events + final.events, key=lambda ev: ev.get("ts", 0))
        base.sources_report = final.sources_report
        return base

    async def _scroll_top(self, page: Page) -> None:
        await page.evaluate("() => window.scrollTo(0, 0)")
        await asyncio.sleep(self._settle_ms / 1000)

    async def _explore_containers(self, page: Page, seen: dict[str, DiscoveredElement]) -> list[ContainerRecord]:
        detected = (await page.evaluate(CONTAINER_DETECT_SCRIPT))[: self._max_containers]
        records: list[ContainerRecord] = []
        try:
            for entry in detected:
                records.append(await self._explore_container(page, seen, entry))
        finally:
            # instrumentation markers are cleaned up after exploration
            await page.evaluate(
                "() => document.querySelectorAll('[data-wde-container]')"
                ".forEach((el) => el.removeAttribute('data-wde-container'))"
            )
        return records

    async def _explore_container(self, page: Page, seen: dict[str, DiscoveredElement], entry: dict) -> ContainerRecord:
        index = entry["index"]
        observation = entry["observation"]
        identity = element_identity(observation)
        container_record = ContainerRecord(
            container_identity=identity,
            container_tag=observation.get("tag", ""),
            elements_found=0,
            scroll_iterations=0,
            scroll_status=STATUS_EXHAUSTED,
        )
        locator = page.locator(f"[data-wde-container='{index}']").first
        try:
            await locator.wait_for(state="attached", timeout=2000)
        except Exception:  # noqa: BLE001
            container_record.scroll_status = STATUS_PARTIAL
            return container_record

        bottom_rounds = 0
        stalls = 0
        new_in_container = 0
        while container_record.scroll_iterations < self._max_scrolls:
            metrics = await locator.evaluate(CONTAINER_METRICS_SCRIPT)
            if metrics["scrollHeight"] <= metrics["clientHeight"] + 2:
                container_record.scroll_status = STATUS_EXHAUSTED  # nothing to scroll inside
                break
            before_top = metrics["scrollTop"]
            await locator.evaluate(CONTAINER_SCROLL_SCRIPT, metrics["clientHeight"] * self._step_ratio)
            container_record.scroll_iterations += 1
            await asyncio.sleep(self._settle_ms / 1000)

            pass_discovery = await self._discovery.scan(page, dom_only=True)
            new = self._collect(pass_discovery, seen)
            new_in_container += new
            metrics = await locator.evaluate(CONTAINER_METRICS_SCRIPT)
            at_bottom = metrics["scrollTop"] + metrics["clientHeight"] >= metrics["scrollHeight"] - 2

            if metrics["scrollTop"] <= before_top:
                stalls += 1
            else:
                stalls = 0
            if stalls >= self._stall_limit:
                container_record.scroll_status = STATUS_PARTIAL
                break

            if at_bottom:
                bottom_rounds = bottom_rounds + 1 if new == 0 else 0
                if bottom_rounds >= self._stabilize_passes:
                    container_record.scroll_status = STATUS_EXHAUSTED
                    break
            else:
                bottom_rounds = 0
        else:
            container_record.scroll_status = STATUS_LIMITED

        if container_record.scroll_iterations == 0:
            container_record.scroll_status = STATUS_EXHAUSTED  # not actually scrollable
        container_record.elements_found = new_in_container
        return container_record
