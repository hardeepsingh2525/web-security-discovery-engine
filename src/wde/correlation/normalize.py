"""Path parameter normalization (plan.md §6.7).

Deterministic segment-level normalization: identifier-like path segments are
replaced with placeholders so the same endpoint hit with different records
produces ONE endpoint definition and MANY observations.

Normalization rules (conservative by design):
- purely numeric segments → ``{id}``
- UUID-shaped segments → ``{uuid}``
- hex strings ≥ 16 chars → ``{hash}``
- opaque tokens (alphanumeric ≥ 20 chars with mixed character classes) → ``{token}``
- everything else is kept verbatim

Never merge two endpoints when the difference is structural rather than an
identifier. When nothing is normalized the template equals the raw path —
flagged ``requires_review`` only when the final segment looks like a
record reference (numeric or opaque token that was not confidently
classified). Query strings are not part of the template; they live on
observations.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_HEX_RE = re.compile(r"^[0-9a-fA-F]{16,}$")
_NUMERIC_RE = re.compile(r"^\d+$")
_TOKEN_RE = re.compile(r"^(?=.*[0-9])(?=.*[A-Za-z])[A-Za-z0-9_-]{20,}$")


def _normalize_segment(segment: str) -> tuple[str, bool]:
    """Return (placeholder_or_original, confidently_normalized)."""
    if _NUMERIC_RE.match(segment):
        return "{id}", True
    if _UUID_RE.match(segment):
        return "{uuid}", True
    if _HEX_RE.match(segment):
        return "{hash}", True
    if _TOKEN_RE.match(segment):
        return "{token}", True
    return segment, False


@dataclass
class PathTemplate:
    template: str
    normalized_segments: int
    requires_review: bool

    def __str__(self) -> str:
        return self.template


def normalize_path(path: str) -> PathTemplate:
    """Normalize a URL path (no query) into its canonical template (§6.7)."""
    clean = urlsplit(path).path or "/"
    segments = [seg for seg in clean.split("/") if seg != ""]
    out: list[str] = []
    normalized_count = 0
    for segment in segments:
        replaced, confident = _normalize_segment(segment)
        if confident:
            normalized_count += 1
        out.append(replaced)
    template = "/" + "/".join(out) if out else "/"
    requires_review = False
    if segments and normalized_count == 0:
        # last segment looked like a reference but was not confidently classified
        last = segments[-1]
        if len(last) >= 12 and _NUMERIC_RE.match(last) is None and " " not in last \
                and not _looks_like_word(last):
            requires_review = True
    return PathTemplate(template=template, normalized_segments=normalized_count,
                        requires_review=requires_review)


def normalize_url(url: str) -> PathTemplate:
    """Normalize a full URL: host dropped, path+fragment reduced to the template."""
    parts = urlsplit(url)
    return normalize_path(parts.path or "/")


def _looks_like_word(segment: str) -> bool:
    """Heuristic: a segment is a 'word' when it is dictionary-like — lowercase
    letters with separators (slug style), e.g. `search`, `my-items`."""
    return bool(re.match(r"^[a-z][a-z0-9_-]*$", segment)) and len(segment) <= 30
