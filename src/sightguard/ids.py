"""ULIDs: server-generated, time-sortable IDs for owners, assets and audit events.

Layout (128 bits): 48-bit Unix time in milliseconds, then 80 bits from ``secrets``. Encoded as 26
Crockford base32 characters, so IDs sort by creation time as plain strings (keyset pagination) and
contain only ``[0-9A-Z]``: safe as file names once ``is_ulid`` has checked them. Isolation never
relies on IDs being secret (the owner filter does that); the randomness only stops enumeration.
"""

from __future__ import annotations

import re
import secrets
import time

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
# 26 chars x 5 bits = 130 bits, so the first char carries only 3 bits (0-7).
ULID_PATTERN = r"[0-7][0-9A-HJKMNP-TV-Z]{25}"
_ULID_RE = re.compile(ULID_PATTERN)


def new_ulid() -> str:
    value = ((time.time_ns() // 1_000_000) << 80) | secrets.randbits(80)
    return "".join(_CROCKFORD[(value >> shift) & 0x1F] for shift in range(125, -1, -5))


def is_ulid(text: str) -> bool:
    return _ULID_RE.fullmatch(text) is not None
