"""Reconciliation, event corroboration and collision surfacing (C6, KI-004)."""

from __future__ import annotations

from wde.discovery.reconcile import DiscoveredElement, merge_event_sources, reconcile
from wde.discovery.sources import element_identity


def _obs(**overrides) -> dict:
    base = {
        "tag": "button",
        "type": "button",
        "role": "",
        "ariaLabel": "",
        "nameAttr": "",
        "placeholder": "",
        "title": "",
        "text": "Create Resource",
        "value": "",
        "ancestorContext": [{"tag": "section", "role": "region", "ariaLabel": "Resources", "rowId": ""}],
        "nearestHeading": "Resources",
        "dialogContext": "",
        "rowText": "",
    }
    base.update(overrides)
    return base


def test_multi_source_observations_merge_into_one_element() -> None:
    elements = reconcile([(_obs(), "dom"), (_obs(), "a11y")])
    assert len(elements) == 1
    assert elements[0].sources == {"dom", "a11y"}
    assert not elements[0].uncertain


def test_identity_matches_selected_spike_scheme() -> None:
    assert element_identity(_obs()) == element_identity(_obs())  # deterministic
    assert element_identity(_obs()) != element_identity(_obs(text="Delete"))


def test_structurally_distinct_same_hash_is_surfaced_as_collision() -> None:
    # rowText is deliberately outside the identity scheme (D-026/D-032): two
    # observations can share an identity while differing structurally
    a = _obs(text="Edit", rowText="Row Alpha content")
    b = _obs(text="Edit", rowText="Row Bravo content")
    assert element_identity(a) == element_identity(b)  # same hash by construction
    assert a["rowText"] != b["rowText"]  # but structurally distinct observations
    elements = reconcile([(a, "dom"), (b, "dom")])
    assert len(elements) == 2  # never silently merged
    assert all(e.collision and e.uncertain for e in elements)


def test_event_corroboration_adds_event_source() -> None:
    elements = reconcile([(_obs(), "dom")])
    matched = merge_event_sources(elements, [{"type": "click", "tag": "button", "text": "Create Resource",
                                              "ariaLabel": ""}])
    assert matched == 1
    assert "event" in elements[0].sources


def test_event_does_not_mismatch() -> None:
    elements = reconcile([(_obs(), "dom")])
    matched = merge_event_sources(elements, [{"type": "click", "tag": "a", "text": "Create Resource",
                                              "ariaLabel": ""}])
    assert matched == 0
    assert "event" not in elements[0].sources


def test_element_key_distinguishes_rows() -> None:
    e1 = DiscoveredElement(observation=_obs(text="Edit"), identity_hash="x")
    e2 = DiscoveredElement(observation=_obs(text="Delete"), identity_hash="x")
    assert e1.element_key != e2.element_key
