"""Production DOM extraction for discovery (Module C1/C6).

Extends the spike extractor: broader candidate selector ([role], [tabindex],
summary/details) plus the browser's computed accessibility surface
(`computedRole`/`computedName`) recorded as *metadata* — deliberately NOT part
of the identity scheme, which is frozen per D-026 (struct-ctx).

`window.__wdeExtract` is installed idempotently so the accessibility scanner
can reuse the same extraction path for resolved candidates.
"""

from __future__ import annotations

import json

from playwright.async_api import Page

EXTRACT_LIB = """
window.__wdeExtract = window.__wdeExtract || ((els) => els.map((el) => {
  const rect = el.getBoundingClientRect();
  const ancestorContext = [];
  let node = el.parentElement;
  let depth = 0;
  while (node && node !== document.body && depth < 14) {
    ancestorContext.push({
      tag: node.tagName.toLowerCase(),
      role: node.getAttribute ? (node.getAttribute('role') || '') : '',
      ariaLabel: node.getAttribute ? (node.getAttribute('aria-label') || '') : '',
      rowId: node.getAttribute ? (node.getAttribute('data-resource-id') || '') : '',
    });
    node = node.parentElement;
    depth += 1;
  }
  const section = el.closest('[data-section]');
  const headingEl = section ? section.querySelector('[data-section-title]') : null;
  const dialogEl = el.closest('[role="dialog"]');
  const dialogTitleEl = dialogEl ? dialogEl.querySelector('[data-dialog-title]') : null;
  const tr = el.closest('tr');
  let computedRole = '';
  let computedName = '';
  try { computedRole = el.computedRole || ''; } catch (e) {}
  try { computedName = (el.computedName || '').trim(); } catch (e) {}
  return {
    tag: el.tagName.toLowerCase(),
    type: el.getAttribute('type') || '',
    role: el.getAttribute('role') || '',
    ariaLabel: el.getAttribute('aria-label') || '',
    nameAttr: el.getAttribute('name') || '',
    placeholder: el.getAttribute('placeholder') || '',
    title: el.getAttribute('title') || '',
    text: (el.textContent || '').trim().slice(0, 120),
    value: el.value !== undefined && el.value !== null ? String(el.value).slice(0, 80) : '',
    rel: el.getAttribute ? (el.getAttribute('rel') || '') : '',
    dropzone: el.getAttribute ? (el.getAttribute('data-dropzone') || '') : '',
    in_sortable: (el.closest && el.closest('[data-sortable]') && el.tagName === 'LI') ? 'true' : '',
    ancestorContext: ancestorContext,
    nearestHeading: headingEl ? (headingEl.textContent || '').trim() : '',
    dialogContext: dialogTitleEl ? (dialogTitleEl.textContent || '').trim() : '',
    rowText: tr ? (tr.textContent || '').trim().slice(0, 200) : '',
    computedRole: computedRole,
    computedName: computedName,
    rect: { x: Math.round(rect.x), y: Math.round(rect.y), w: Math.round(rect.width), h: Math.round(rect.height) },
  };
}));
"""

SELECTOR = (
    "button, a, input, select, textarea, summary, "
    "[role], [onclick], [tabindex], [contenteditable='true']"
)

VISIBILITY_FILTER = """
const isVisible = (el) => {
  const style = getComputedStyle(el);
  if (style.display === 'none' || style.visibility === 'hidden') return false;
  const rect = el.getBoundingClientRect();
  return rect.width > 0 && rect.height > 0;
};
"""

DOM_EXTRACT = EXTRACT_LIB + f"""
() => {{
  {VISIBILITY_FILTER}
  const els = Array.from(document.querySelectorAll("{SELECTOR}")).filter(isVisible);
  return window.__wdeExtract(els);
}}
"""


async def extract_dom_observations(page: Page) -> list[dict]:
    """Extract visible candidate interactive elements (C1)."""
    raw = await page.evaluate(DOM_EXTRACT)
    return json.loads(json.dumps(raw))
