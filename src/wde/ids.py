"""UUIDv7 identifiers (TD-017): time-ordered, index-friendly primary keys.

Implements RFC 9562 UUIDv7 with a **monotonic counter within the same
millisecond** (rand_a as the counter, per RFC 9562 §5.3 ordering guidance), so
ids generated in the same tick sort in creation order — relied upon by
tie-break queries such as the checkpoint "latest" lookup.
"""

from __future__ import annotations

import secrets
import threading
import time
import uuid

_lock = threading.Lock()
_last_ms = 0
_counter = 0


def uuid7() -> uuid.UUID:
    """Return a new RFC 9562 UUIDv7 (monotonic within a millisecond)."""
    global _last_ms, _counter
    with _lock:
        ms = time.time_ns() // 1_000_000
        if ms == _last_ms:
            _counter = (_counter + 1) & 0x0FFF
        else:
            _last_ms = ms
            _counter = secrets.randbits(12)
    rand_b = secrets.randbits(62)
    raw = bytearray(16)
    raw[0:6] = ms.to_bytes(6, "big")
    raw[6] = 0x70 | (_counter >> 8)  # version 7 + counter[11:8]
    raw[7] = _counter & 0xFF  # counter[7:0]
    raw[8] = 0x80 | ((rand_b >> 56) & 0x3F)  # variant 10 + rand_b[61:56]
    raw[9:16] = (rand_b & ((1 << 56) - 1)).to_bytes(7, "big")  # rand_b[55:0]
    return uuid.UUID(bytes=bytes(raw))
