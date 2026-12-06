"""Pagination detection (plan.md §16 Phase 3).

Detection only in this phase: identifies pagination controls among discovered
elements so the planner can enqueue page traversal later (Phase 4). Matching
is intentionally conservative: explicit `rel="next"/"prev"`, pagination
aria-labels, or well-known pager text. Anything ambiguous is NOT a paginator —
a false paginator would cause real navigation.
"""

from __future__ import annotations

import re

PAGINATOR_TEXT = re.compile(
    r"^(next|previous|prev|older|newer|»|«|›|‹|>>|<<|more pages)$|^(page|go to page)\s*\d+$",
    re.IGNORECASE,
)
PAGINATOR_ARIA = re.compile(r"^(next page|previous page|go to page \d+|page \d+)$", re.IGNORECASE)


def is_paginator(observation: dict) -> bool:
    """True when an element observation looks like a pagination control."""
    if observation.get("tag") not in {"a", "button", "input"}:
        return False
    rel = (observation.get("rel") or "").strip().lower()
    if rel in {"next", "prev", "previous"}:
        return True
    aria = (observation.get("ariaLabel") or "").strip()
    text = (observation.get("text") or "").strip()
    title = (observation.get("title") or "").strip()
    if PAGINATOR_ARIA.match(aria):
        return True
    if PAGINATOR_TEXT.match(text) or PAGINATOR_TEXT.match(title):
        return True
    return False
