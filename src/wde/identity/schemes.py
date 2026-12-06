"""Element fingerprint schemes for stable identity (KI-004, TD-014).

All schemes operate on an *observation dict* extracted from the live DOM and
deliberately ignore the two noise sources that break identity on real
applications: element ``id``/``class`` (build-randomized) and ``data-spike-id``
(fixture ground truth, never read by schemes).

Three schemes are implemented for the Phase 0 spike:

- A ``attr-sig``   : semantic attributes only (tag, type, role, accessible text).
- B ``struct-ctx`` : A + nearest labelled/identified ancestor signature
                     (region role/label, form, dialog, table row identifier).
- C ``text-ctx``   : A + semantic context text (dialog title, section heading,
                     row text).

Pre-registered selection rule for the spike: a scheme is eligible if identity
stability is >= 0.95 on the re-render, navigation and modal-reopen scenarios;
among eligible schemes, fewest collisions wins; ties break on the data-change
scenario (context that mutates with record data loses).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable

SchemeFn = Callable[[dict], str]

SCHEME_A = "attr-sig"
SCHEME_B = "struct-ctx"
SCHEME_C = "text-ctx"
SCHEMES: tuple[str, ...] = (SCHEME_A, SCHEME_B, SCHEME_C)

# Ancestor tags/attributes considered stable structural context.
_ANCHOR_TAGS = {"form", "dialog", "table", "nav", "main", "header", "aside", "section"}


def _hash(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def _attr_signature(obs: dict) -> dict:
    """Scheme A inputs: attributes that survive framework re-render."""
    return {
        "v": 1,
        "tag": obs.get("tag", ""),
        "type": obs.get("type", ""),
        "role": obs.get("role", ""),
        "aria": obs.get("ariaLabel", ""),
        "name": obs.get("nameAttr", ""),
        "placeholder": obs.get("placeholder", ""),
        "title": obs.get("title", ""),
        "text": obs.get("text", ""),
        "value": obs.get("value", ""),
    }


def scheme_attr_sig(obs: dict) -> str:
    """Scheme A: semantic attributes only.

    Weakness: identical controls in different containers share one identity.
    """
    return _hash(_attr_signature(obs))


def _anchor_signature(obs: dict) -> str:
    """First (nearest) ancestor carrying a stable identifying context."""
    for node in obs.get("ancestorContext", []):
        tag = node.get("tag", "")
        row_id = node.get("rowId", "")
        aria = node.get("ariaLabel", "")
        role = node.get("role", "")
        if row_id or aria or role or tag in _ANCHOR_TAGS:
            return f"{tag}|role={role}|aria={aria}|row={row_id}"
    return ""


def scheme_struct_ctx(obs: dict) -> str:
    """Scheme B: attributes + nearest stable structural ancestor.

    Resolves identical controls in different containers via structural
    identifiers (row ids, labelled regions). Identifier-free containers fall
    back to the nearest landmark, which may merge — surfaced as a collision,
    never silently.
    """
    payload = _attr_signature(obs)
    payload["anchor"] = _anchor_signature(obs)
    return _hash(payload)


def _context_text(obs: dict) -> str:
    return json.dumps(
        {
            "dialog": obs.get("dialogContext", ""),
            "heading": obs.get("nearestHeading", ""),
            "row": obs.get("rowText", ""),
        },
        sort_keys=True,
    )


def scheme_text_ctx(obs: dict) -> str:
    """Scheme C: attributes + semantic context text.

    Resolves collisions without structural identifiers, but context mutates
    when record data changes, so identity can drift with the data (tested by
    the spike's data-change scenario).
    """
    payload = _attr_signature(obs)
    payload["ctx"] = _context_text(obs)
    return _hash(payload)


SCHEME_FUNCTIONS: dict[str, SchemeFn] = {
    SCHEME_A: scheme_attr_sig,
    SCHEME_B: scheme_struct_ctx,
    SCHEME_C: scheme_text_ctx,
}


def fingerprint(obs: dict, scheme: str) -> str:
    try:
        fn = SCHEME_FUNCTIONS[scheme]
    except KeyError as exc:
        raise KeyError(f"Unknown fingerprint scheme: {scheme}") from exc
    return fn(obs)


def collisions(snapshot: list[dict], scheme: str) -> dict:
    """Count identities that merged two or more distinct ground-truth elements.

    Ground truth comes from ``spikeId`` (fixture-only attribute); a collision
    is a hash group containing more than one distinct spikeId.
    """
    groups: dict[str, set[str]] = {}
    for obs in snapshot:
        spike_id = obs.get("spikeId")
        if not spike_id:
            continue
        groups.setdefault(fingerprint(obs, scheme), set()).add(spike_id)
    merged = {h: ids for h, ids in groups.items() if len(ids) > 1}
    return {
        "merged_hash_groups": len(merged),
        "merged_element_ids": sorted(i for ids in merged.values() for i in ids),
    }


def stability(before: list[dict], after: list[dict], scheme: str) -> dict:
    """Fraction of ground-truth elements present in both snapshots keeping the same hash."""
    before_by_id = {o["spikeId"]: o for o in before if o.get("spikeId")}
    after_by_id = {o["spikeId"]: o for o in after if o.get("spikeId")}
    common = set(before_by_id) & set(after_by_id)
    if not common:
        return {"common": 0, "stable": 0, "rate": None}
    stable = sum(
        1
        for spike_id in common
        if fingerprint(before_by_id[spike_id], scheme) == fingerprint(after_by_id[spike_id], scheme)
    )
    return {"common": len(common), "stable": stable, "rate": round(stable / len(common), 4)}
