"""Parse human-friendly durations.

We accept compact forms:
  - `90s`, `5m`, `2h`, `1d`, `1w`
  - Combined: `1h30m`, `2h5m10s`, `1w2d`
  - Spaces and commas between pairs: `1h 30m`, `1 hour, 30 minutes`

Returns total seconds as an int.
"""

from __future__ import annotations

import re


_UNIT_PATTERN = r"(?:weeks?|wks?|w|days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)"
_DURATION_RE = re.compile(
    r"(?P<num>\d+)\s*(?P<unit>" + _UNIT_PATTERN + r")",
    flags=re.IGNORECASE,
)
_SEPARATOR_RE = re.compile(r"\s*,?\s*")


def parse_duration_to_seconds(raw: str) -> int:
    s = (raw or "").strip()
    if not s:
        raise ValueError("Empty duration")

    total = 0
    pos = 0
    while pos < len(s):
        if pos:
            pos = _SEPARATOR_RE.match(s, pos).end()
        m = _DURATION_RE.match(s, pos)
        if not m:
            raise ValueError(f"Invalid duration: {raw}")
        pos = m.end()

        n = int(m.group("num"))
        u = m.group("unit").lower()

        mult = 0
        if u.startswith("w"):
            mult = 7 * 86400
        elif u.startswith("d"):
            mult = 86400
        elif u.startswith("h"):
            mult = 3600
        elif u.startswith("m"):
            mult = 60
        elif u.startswith("s"):
            mult = 1

        total += n * mult

    if total <= 0:
        raise ValueError("Duration must be > 0")

    return int(total)

