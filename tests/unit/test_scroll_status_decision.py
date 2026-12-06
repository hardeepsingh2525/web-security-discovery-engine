"""Completion decision + pagination detection (G4, plan.md §16 Phase 3)."""

from __future__ import annotations

from wde.scrolling.engine import STATUS_EXHAUSTED, STATUS_LIMITED, STATUS_PARTIAL, decide_status
from wde.scrolling.pagination import is_paginator


def _obs(**overrides) -> dict:
    base = {
        "tag": "a",
        "type": "",
        "role": "link",
        "ariaLabel": "",
        "nameAttr": "",
        "placeholder": "",
        "title": "",
        "text": "Next",
        "value": "",
        "rel": "",
        "ancestorContext": [],
        "nearestHeading": "",
        "dialogContext": "",
        "rowText": "",
    }
    base.update(overrides)
    return base


def test_bottom_and_stable_is_exhausted() -> None:
    status, reason = decide_status(reached_bottom=True, iterations=10, max_scrolls=40,
                                   scrollable=True, stabilized=True)
    assert status == STATUS_EXHAUSTED and reason is None


def test_iteration_cap_is_limited() -> None:
    status, reason = decide_status(reached_bottom=False, iterations=40, max_scrolls=40,
                                   scrollable=True, stabilized=False)
    assert status == STATUS_LIMITED and "max scroll" in reason


def test_stall_is_partial() -> None:
    status, reason = decide_status(reached_bottom=False, iterations=6, max_scrolls=40,
                                   scrollable=True, stabilized=False, stalled=True)
    assert status == STATUS_PARTIAL and "stopped advancing" in reason


def test_content_stopped_is_partial() -> None:
    status, reason = decide_status(reached_bottom=False, iterations=6, max_scrolls=40,
                                   scrollable=True, stabilized=False, stalled=False)
    assert status == STATUS_PARTIAL and "stopped loading" in reason


def test_unscrollable_page_is_exhausted() -> None:
    status, reason = decide_status(reached_bottom=True, iterations=0, max_scrolls=40,
                                   scrollable=False, stabilized=True)
    assert status == STATUS_EXHAUSTED and reason is None


def test_rel_next_and_prev_are_paginators() -> None:
    assert is_paginator(_obs(rel="next", text="Next"))
    assert is_paginator(_obs(rel="prev", text="Previous"))


def test_aria_and_text_paginators() -> None:
    assert is_paginator(_obs(ariaLabel="Next page", text=""))
    assert is_paginator(_obs(ariaLabel="Page 2", text="2"))
    assert is_paginator(_obs(text="»"))


def test_regular_links_are_not_paginators() -> None:
    assert not is_paginator(_obs(text="Sign out", rel=""))
    assert not is_paginator(_obs(text="Create Resource (JSON)", tag="button"))
    assert not is_paginator(_obs(text="Download report", ariaLabel="Download report"))
    assert not is_paginator(_obs(text="View documentation"))  # contains no pager pattern


def test_non_actionable_tags_are_not_paginators() -> None:
    assert not is_paginator(_obs(tag="h2", text="Next"))
