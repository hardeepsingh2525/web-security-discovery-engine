"""Visual discovery interface (C3, D-024).

The interface, not the model: a vision callable (the operator-configured
``vision`` LLM role behind the adapter in production; a fake in tests) receives
a screenshot and returns candidate boxes. Each box is resolved to a DOM element
via ``document.elementFromPoint`` at the box centre and reconciled:

- resolved element matches a discovered element → the element gains the
  ``visual`` source,
- resolved element was not otherwise discovered → it becomes a new candidate
  observation (source ``visual``),
- the box resolves to background/body → recorded as an UNCERTAIN candidate in
  the report; it is never merged and never clicked (D-024).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from playwright.async_api import Page

from wde.discovery.extractor import EXTRACT_LIB
from wde.discovery.sources import element_identity
from wde.logging_setup import get_logger

log = get_logger(__name__)

VisionCallable = Callable[[bytes], Awaitable[list[dict[str, Any]]]]

RESOLVE_SCRIPT = EXTRACT_LIB + """
(boxes) => {
  const hits = [];
  for (const b of boxes) {
    const cx = b.x + (b.w || 0) / 2;
    const cy = b.y + (b.h || 0) / 2;
    const el = document.elementFromPoint(cx, cy);
    if (!el || el === document.body || el === document.documentElement) {
      hits.push({ ...b, resolved: false });
      continue;
    }
    hits.push({ ...b, resolved: true, __el: el });
  }
  // shared extractor → observations structurally identical to the DOM scan,
  // so visual-resolved elements carry the same identity (D-026)
  const obs = window.__wdeExtract(hits.filter((h) => h.resolved).map((h) => h.__el));
  const out = [];
  let oi = 0;
  for (const h of hits) {
    if (h.resolved) {
      out.push({ box: { x: h.x, y: h.y, w: h.w, h: h.h, label: h.label }, resolved: true, observation: obs[oi++] });
    } else {
      out.push({ box: { x: h.x, y: h.y, w: h.w, h: h.h, label: h.label }, resolved: false });
    }
  }
  return out;
}
"""


@dataclass
class VisualReport:
    boxes: int = 0
    merged: int = 0
    new_candidates: list[dict] = field(default_factory=list)
    uncertain: list[dict] = field(default_factory=list)


class VisualScanner:
    source = "visual"

    def __init__(self, vision: VisionCallable | None) -> None:
        self._vision = vision

    async def scan(self, page: Page, discovered: list) -> tuple[list[dict], VisualReport]:
        """Return (new candidate observations, report). Merging into ``discovered`` happens here."""
        report = VisualReport()
        if self._vision is None:
            return [], report

        screenshot = await page.screenshot()
        boxes = await self._vision(screenshot)
        report.boxes = len(boxes)
        if not boxes:
            return [], report

        resolved = await page.evaluate(RESOLVE_SCRIPT, boxes)
        for hit in resolved:
            if not hit.get("resolved"):
                report.uncertain.append(hit["box"])  # D-024: never merged, never clicked
                continue
            observation = hit["observation"]
            identity = element_identity(observation)
            match = next((d for d in discovered if d.identity_hash == identity), None)
            if match is not None:
                match.sources.add(self.source)
                report.merged += 1
            else:
                report.new_candidates.append(observation)
        log.info("discovery.visual", boxes=report.boxes, merged=report.merged,
                 new=len(report.new_candidates), uncertain=len(report.uncertain))
        return report.new_candidates, report
