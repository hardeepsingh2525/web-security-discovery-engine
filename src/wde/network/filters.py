"""Traffic classification (D-013, plan.md §6.1).

Deterministic and configurable: static assets by extension and resource type;
third-party by host mismatch against the engagement target plus configured
third-party patterns. Unclassified traffic stays in the inventory — the
filter never silently drops anything from raw capture.
"""

from __future__ import annotations

import fnmatch
from urllib.parse import urlsplit

STATIC_EXTENSIONS = frozenset(
    {".js", ".mjs", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".woff", ".woff2", ".ttf", ".otf", ".map", ".webp", ".avif"}
)
STATIC_RESOURCE_TYPES = frozenset({"image", "stylesheet", "script", "font", "media", "manifest"})

CLASSIFICATION_FIRST_PARTY = "first_party"
CLASSIFICATION_STATIC = "static"
CLASSIFICATION_THIRD_PARTY = "third_party"


def _host(url: str) -> str:
    # hostname (not netloc): excludes the port so app.example:8443 matches app.example
    host = urlsplit(url).hostname
    return (host or "").lower()


def normalize_host(value: str) -> str:
    """Normalize a host given as scheme://host[:port], host[:port] or host."""
    if "://" in value:
        return (urlsplit(value).hostname or "").lower()
    return (urlsplit("http://" + value).hostname or "").lower()


def is_static(url: str, resource_type: str = "") -> bool:
    path = urlsplit(url).path.lower()
    if f".{path.rsplit('.', 1)[-1]}" in STATIC_EXTENSIONS and "." in path.rsplit("/", 1)[-1]:
        return True
    return resource_type.lower() in STATIC_RESOURCE_TYPES


def is_third_party(url: str, target_host: str, third_party_hosts: list[str]) -> bool:
    host = _host(url)
    if not host:
        return False
    if host == normalize_host(target_host):
        return False
    for pattern in third_party_hosts:
        if fnmatch.fnmatch(host, pattern.lower()):
            return True
    # any host differing from the engagement target and not explicitly
    # allow-listed as part of the application is third-party by default
    return True


def classify(
    url: str,
    *,
    resource_type: str = "",
    content_type: str = "",
    target_host: str,
    third_party_hosts: list[str] | None = None,
    inventory_excludes: list[str] | None = None,
) -> str:
    """Classify a request. Order: static → third-party → first-party.

    ``inventory_excludes`` is advisory metadata for the inventory builder; the
    classification itself is always computed so raw capture stays complete.
    """
    third_party_hosts = third_party_hosts or []
    if is_static(url, resource_type):
        return CLASSIFICATION_STATIC
    if is_third_party(url, target_host, third_party_hosts):
        return CLASSIFICATION_THIRD_PARTY
    return CLASSIFICATION_FIRST_PARTY


def in_inventory(classification: str, inventory_excludes: list[str] | None) -> bool:
    """Whether a classification belongs in the API inventory (D-013).

    ``None`` means the operator has not configured exclusions (defaults apply);
    an explicit empty list excludes nothing.
    """
    excludes = ["static", "third_party"] if inventory_excludes is None else inventory_excludes
    return classification not in excludes
