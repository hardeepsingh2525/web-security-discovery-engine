"""Page state fingerprint (plan.md §10, deferred Phase 0 design task — decided here, D-032).

**Design (pre-registered before validation):** a page state is identified by
its route (path + fragment; query strings excluded as volatile identifiers)
plus the *set* of interactive element identities currently present (sorted
``struct-ctx`` hashes). Data-dependent text is deliberately excluded: element
identity is stable under record-data change per the Phase 0 spike, so state
equivalence must be too.

Consequences (intended):
- framework re-render with identical surface → same fingerprint (cache hit, branch dedup),
- opening a modal / navigating → different fingerprint (new branch),
- record renames, counters in data → same fingerprint.

Validation lives in `tests/unit/test_state_fingerprint.py` and the integration
suite (re-render vs modal vs navigation on the fixture app).
"""

from __future__ import annotations

import hashlib
import json
from urllib.parse import urlsplit


def route_of(url: str) -> str:
    """State route: path + fragment; query excluded (volatile identifiers)."""
    parts = urlsplit(url)
    fragment = f"#{parts.fragment}" if parts.fragment else ""
    return f"{parts.path or '/'}{fragment}"


def state_fingerprint(route: str, identity_hashes: list[str]) -> str:
    payload = {"v": 1, "route": route, "elements": sorted(set(identity_hashes))}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def state_fingerprint_for_url(url: str, identity_hashes: list[str]) -> str:
    return state_fingerprint(route_of(url), identity_hashes)
