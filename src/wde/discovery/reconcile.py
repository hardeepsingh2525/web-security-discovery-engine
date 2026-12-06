"""Reconciliation (C6): merge multi-source observations into one inventory.

Identity is ``struct-ctx`` (D-026). Observations from different sources that
hash identically are one element with a merged source set. A hash collision
(two structurally distinct observations sharing an identity) is *surfaced*:
both records are kept, marked uncertain+collision, and the registry will not
silently merge them (KI-004, plan.md C6).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from wde.discovery.sources import element_identity


@dataclass
class DiscoveredElement:
    observation: dict
    identity_hash: str
    sources: set[str] = field(default_factory=set)
    uncertain: bool = False
    collision: bool = False

    @property
    def element_key(self) -> str:
        """Raw distinctness key used only for collision detection."""
        from wde.discovery.reconcile import element_key as _key

        return _key(self.observation)


KEY_FIELDS = (
    "tag", "type", "role", "ariaLabel", "nameAttr", "placeholder", "title",
    "text", "value", "nearestHeading", "dialogContext", "rowText",
)


def element_key(observation: dict) -> str:
    """Raw structural distinctness key (identity-excluded fields still count)."""
    return "|".join(str(observation.get(k, "")) for k in KEY_FIELDS)


def reconcile(observations: list[tuple[dict, str]]) -> list[DiscoveredElement]:
    """Merge (observation, source) pairs into deduplicated elements."""
    by_identity: dict[str, list[DiscoveredElement]] = {}
    elements: list[DiscoveredElement] = []

    for observation, source in observations:
        identity = element_identity(observation)
        bucket = by_identity.setdefault(identity, [])
        match = next((e for e in bucket if e.element_key == element_key(observation)), None)
        if match is not None:
            match.sources.add(source)
            continue
        element = DiscoveredElement(observation=observation, identity_hash=identity, sources={source})
        bucket.append(element)
        elements.append(element)

    # surface collisions: same identity, structurally different observations
    for _identity, bucket in by_identity.items():
        if len(bucket) > 1:
            for element in bucket:
                element.uncertain = True
                element.collision = True
    return elements


def merge_event_sources(elements: list[DiscoveredElement], events: list[dict]) -> int:
    """Add the ``event`` source to elements corroborated by instrumentation (C4)."""
    matched = 0
    for element in elements:
        for event in events:
            if _event_matches(element.observation, event):
                element.sources.add("event")
                matched += 1
                break
    return matched


def _event_matches(observation: dict, event: dict) -> bool:
    same_tag = observation.get("tag") == event.get("tag")
    label_match = (
        observation.get("ariaLabel")
        and observation.get("ariaLabel") == event.get("ariaLabel")
    ) or (observation.get("text") and observation.get("text") == event.get("text"))
    return same_tag and bool(label_match)
