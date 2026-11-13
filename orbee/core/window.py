"""Look-back windows as people and agents type them: `30m`, `24h`, `7d`."""

from __future__ import annotations

import re
from datetime import timedelta

from orbee.core.errors import InvalidWindowError

_WINDOW = re.compile(r"^(\d+)([mhd])$")
_UNITS = {"m": "minutes", "h": "hours", "d": "days"}


def parse_window(value: str) -> timedelta:
    """`30m`, `24h`, `7d` → timedelta. Raises InvalidWindowError for anything else, zero included."""
    match = _WINDOW.match(value.strip())
    if match is None or int(match.group(1)) == 0:
        raise InvalidWindowError(f"{value!r}: expected a positive duration such as 30m, 24h or 7d")
    amount, unit = match.groups()
    return timedelta(**{_UNITS[unit]: int(amount)})
