"""Keyboard traversal probe (G3/D-014, KI-023).

One implementation, two consumers:
- the executor's ``key_sweep`` op (behind ``exploration.keyboard_exploration``)
- the DiscoveryAuditor's keyboard-traversal pass (independent reconciliation)

Read-only by construction: the probe presses Tab, Ctrl/Cmd+K and Escape — it
never activates a control (no Enter, no click), so traversal cannot mutate
application state. The sweep records ``document.activeElement`` after each Tab
step; the palette probe records whether a command-palette input appeared.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from playwright.async_api import Page

from wde.logging_setup import get_logger

log = get_logger(__name__)

MAX_SWEEP_STEPS = 15
PALETTE_SETTLE_MS = 300

FOCUS_INFO_SCRIPT = """
() => { const el = document.activeElement;
  return el && el.tagName ? {tag: el.tagName.toLowerCase(),
   role: el.getAttribute('role') || '',
   aria: el.getAttribute('aria-label') || '',
   text: (el.textContent || '').trim().slice(0, 60),
   type: el.getAttribute('type') || ''} : null; }
"""

PALETTE_SELECTOR = "[role='dialog'] input, .palette input, [data-palette] input"


@dataclass
class KeyboardProbe:
    """Result of one bounded keyboard traversal."""

    focused: list[dict] = field(default_factory=list)
    palette_found: bool = False

    @property
    def summary(self) -> str:
        return (f"key sweep: {len(self.focused)} focused controls; "
                f"palette={'found' if self.palette_found else 'absent'}")


async def keyboard_probe(page: Page, *, max_steps: int = MAX_SWEEP_STEPS) -> KeyboardProbe:
    """Bounded Tab sweep + command-palette probe on the current surface."""
    probe = KeyboardProbe()
    await page.keyboard.press("Control+k")
    await page.wait_for_timeout(PALETTE_SETTLE_MS)
    palette_input = page.locator(PALETTE_SELECTOR).first
    try:
        probe.palette_found = await palette_input.is_visible()
    except Exception:  # noqa: BLE001
        probe.palette_found = False
    for _ in range(max_steps):
        await page.keyboard.press("Tab")
        try:
            info = await page.evaluate(FOCUS_INFO_SCRIPT)
        except Exception:  # noqa: BLE001
            info = None
        if info:
            probe.focused.append(info)
    if probe.palette_found:
        # the palette input itself (focused while the overlay was open; the
        # overlay has usually closed by the time the caller re-scans)
        probe.focused.append({"tag": "input", "role": "", "aria": "command palette",
                              "text": "command-palette input", "type": ""})
    await page.keyboard.press("Escape")
    log.info("keyboard.probed", focused=len(probe.focused), palette=probe.palette_found)
    return probe
