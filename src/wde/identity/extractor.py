"""DOM element extraction for identity fingerprinting.

The extraction script returns observations consumed by the fingerprint
schemes. It collects *candidate* interactive elements only (C1 discipline) and
carries the ground-truth ``data-spike-id`` for spike scoring — schemes never
read it in production.
"""

from __future__ import annotations

import json

from playwright.async_api import Page

EXTRACT_SCRIPT = """
() => {
  const selector = [
    'button', 'a', 'input', 'select', 'textarea',
    '[role="button"]', '[role="link"]', '[role="checkbox"]', '[role="radio"]',
    '[role="tab"]', '[role="menuitem"]', '[role="switch"]',
    '[onclick]', '[contenteditable="true"]'
  ].join(', ');
  const isVisible = (el) => {
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  return Array.from(document.querySelectorAll(selector))
    .filter(isVisible)
    .map((el) => {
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
      return {
        spikeId: el.getAttribute('data-spike-id') || null,
        tag: el.tagName.toLowerCase(),
        type: el.getAttribute('type') || '',
        role: el.getAttribute('role') || '',
        ariaLabel: el.getAttribute('aria-label') || '',
        nameAttr: el.getAttribute('name') || '',
        placeholder: el.getAttribute('placeholder') || '',
        title: el.getAttribute('title') || '',
        text: (el.textContent || '').trim().slice(0, 120),
        value: el.value !== undefined && el.value !== null ? String(el.value).slice(0, 80) : '',
        ancestorContext: ancestorContext,
        nearestHeading: headingEl ? (headingEl.textContent || '').trim() : '',
        dialogContext: dialogTitleEl ? (dialogTitleEl.textContent || '').trim() : '',
        rowText: tr ? (tr.textContent || '').trim().slice(0, 200) : '',
        rect: { x: Math.round(rect.x), y: Math.round(rect.y), w: Math.round(rect.width), h: Math.round(rect.height) },
      };
    });
}
"""


async def extract_interactive_elements(page: Page) -> list[dict]:
    """Return observations of visible candidate interactive elements."""
    raw = await page.evaluate(EXTRACT_SCRIPT)
    return json.loads(json.dumps(raw))  # normalize to plain dicts
