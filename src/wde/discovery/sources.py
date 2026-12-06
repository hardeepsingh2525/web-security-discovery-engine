"""Discovery sources (plan.md Module C).

- ``DomScanner``      (C1): selector-based DOM extraction of candidates.
- ``A11yScanner``     (C2): Chromium accessibility surface. Candidates are
  enumerated via CDP ``Accessibility.getFullAXTree`` (KI-002:
  ``page.accessibility.snapshot()`` is deprecated); each candidate is resolved
  to a full DOM observation by matching against the browser's computed role /
  computed name for every element (one round-trip). Elements whose computed
  role is interactive are discovered even when no CSS selector heuristic would
  match them; CDP candidates that cannot be resolved to an element are
  reported as unresolved (never invented).
- ``EventInstrumentor``(C4): capture-phase listeners buffering click/change/
  submit/keydown targets; installed for the live document *and* as an init
  script for future navigations.

Honesty note (KI-005): the accessibility scan shares the browser's AX
implementation with the DOM scan, so "independence" here means a different
discovery mechanism, not a different renderer.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from playwright.async_api import Page

from wde.discovery.extractor import EXTRACT_LIB, VISIBILITY_FILTER, extract_dom_observations
from wde.identity.schemes import fingerprint
from wde.logging_setup import get_logger

log = get_logger(__name__)

INTERACTIVE_AX_ROLES = frozenset(
    {
        "button", "link", "textbox", "searchbox", "combobox", "checkbox", "radio",
        "slider", "spinbutton", "switch", "tab", "menuitem", "menuitemcheckbox",
        "menuitemradio", "option", "treeitem", "summary", "disclosure",
        # Chromium exposes <summary> with this internal role string
        "disclosuretriangle",
    }
)

AX_RESOLVE_SCRIPT = EXTRACT_LIB + f"""
(candidates) => {{
  {VISIBILITY_FILTER}
  const interactive = new Set({sorted(INTERACTIVE_AX_ROLES)!r});
  const matched = [];
  const seen = new Set();
  for (const el of Array.from(document.querySelectorAll('*'))) {{
    if (!isVisible(el)) continue;
    let role = '';
    let name = '';
    try {{ role = (el.computedRole || '').toString(); }} catch (e) {{}}
    try {{ name = (el.computedName || '').toString().trim(); }} catch (e) {{}}
    const aria = el.getAttribute ? (el.getAttribute('aria-label') || '') : '';
    const roleAttr = el.getAttribute ? (el.getAttribute('role') || '') : '';
    const text = (el.textContent || '').trim().slice(0, 120);
    const roleHit = interactive.has(role);
    // computedRole is unavailable in some headless builds: match candidates by
    // AX role attribute, AX name against aria-label, or AX name against text.
    // KI-014 guard: name matching must not capture structural ancestors whose
    // textContent merely CONTAINS a control label (sections, forms, ...) —
    // require the element itself to look like a plausible control.
    const plausibleControl = !!el.matches(
      'button, a, input, select, textarea, summary, [role], [onclick], [tabindex], [contenteditable="true"]'
    );
    const candidateHit = candidates.some(
      (c) =>
        (c.role && plausibleControl && (c.role === role || c.role === roleAttr)) ||
        (c.name && plausibleControl && ((aria && c.name === aria) || (text && c.name === text)))
    );
    if (roleHit || candidateHit) {{
      const key = el.tagName + '|' + (el.getAttribute('aria-label') || '') + '|' + role;
      if (seen.has(key)) continue;
      seen.add(key);
      matched.push(el);
    }}
  }}
  return window.__wdeExtract(matched);
}}
"""


@dataclass
class SourceReport:
    source: str
    candidates: int
    observations: int
    unresolved: list[dict] = field(default_factory=list)


class DomScanner:
    source = "dom"

    async def scan(self, page: Page) -> tuple[list[dict], SourceReport]:
        observations = await extract_dom_observations(page)
        return observations, SourceReport(source=self.source, candidates=len(observations), observations=len(observations))


class A11yScanner:
    source = "a11y"

    async def scan(self, page: Page) -> tuple[list[dict], SourceReport]:
        session = await page.context.new_cdp_session(page)
        unresolved: list[dict] = []
        try:
            tree = await session.send("Accessibility.getFullAXTree")
            candidates = []
            for node in tree.get("nodes", []):
                role = ((node.get("role") or {}).get("value", "") or "").lower()
                name = (node.get("name") or {}).get("value", "")
                if role in INTERACTIVE_AX_ROLES and node.get("backendDOMNodeId"):
                    candidates.append({"role": role, "name": name, "backendDOMNodeId": node.get("backendDOMNodeId")})
            observations = await page.evaluate(AX_RESOLVE_SCRIPT, candidates)

            # candidates that matched no element are reported, never invented
            for candidate in candidates:
                resolved = any(
                    (candidate["role"] and candidate["role"] == o.get("role"))
                    or (candidate["name"] and candidate["name"] in (o.get("ariaLabel"), o.get("text")))
                    for o in observations
                )
                if not resolved:
                    unresolved.append({"role": candidate["role"], "name": candidate["name"]})
        finally:
            try:
                await session.detach()
            except Exception:  # noqa: BLE001 - session may already be gone
                pass
        log.info("discovery.a11y", candidates=len(candidates), observations=len(observations),
                 unresolved=len(unresolved))
        return observations, SourceReport(source=self.source, candidates=len(candidates),
                                          observations=len(observations), unresolved=unresolved)


class EventInstrumentor:
    """Capture-phase event instrumentation (C4, supplementary per spec)."""

    source = "event"

    INSTALL_SCRIPT = """
    () => {
      if (window.__wdeEvents) return;
      window.__wdeEvents = [];
      const record = (type) => (e) => {
        const el = e.target;
        if (!el || !el.tagName) return;
        window.__wdeEvents.push({
          type: type,
          tag: el.tagName.toLowerCase(),
          ariaLabel: el.getAttribute ? (el.getAttribute('aria-label') || '') : '',
          role: el.getAttribute ? (el.getAttribute('role') || '') : '',
          text: (el.textContent || '').trim().slice(0, 120),
          ts: Date.now(),
        });
      };
      document.addEventListener('click', record('click'), true);
      document.addEventListener('change', record('change'), true);
      document.addEventListener('submit', record('submit'), true);
      document.addEventListener('keydown', record('keydown'), true);
    }
    """

    def __init__(self) -> None:
        self._installed_pages: set[int] = set()

    async def install(self, page: Page) -> None:
        """Install for the live document now and for future navigations."""
        await page.evaluate(self.INSTALL_SCRIPT)
        await page.add_init_script(self.INSTALL_SCRIPT)  # survives navigation
        self._installed_pages.add(id(page))

    async def collect(self, page: Page) -> list[dict]:
        try:
            events = await page.evaluate("() => { const e = window.__wdeEvents || []; window.__wdeEvents = []; return e; }")
        except Exception:  # noqa: BLE001 - page may be mid-navigation
            return []
        import json

        return json.loads(json.dumps(events))

    @staticmethod
    def matches(observation: dict, event: dict) -> bool:
        """An event corroborates an element when tag and label/text agree."""
        same_tag = observation.get("tag") == event.get("tag")
        label_match = (
            observation.get("ariaLabel")
            and observation.get("ariaLabel") == event.get("ariaLabel")
        ) or (observation.get("text") and observation.get("text") == event.get("text"))
        return same_tag and bool(label_match)


def element_identity(observation: dict) -> str:
    """struct-ctx identity for an observation (D-026 — the selected spike scheme)."""
    return fingerprint(observation, "struct-ctx")
