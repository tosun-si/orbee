from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from orbee.core.errors import InvalidScopeError


@dataclass(frozen=True, slots=True)
class Scope:
    """What an answer looks at: a time window and, optionally, a set of projects.

    An empty `projects` means every project the source covers. The source decides what that
    is, so every answer reports the source next to the scope.
    """

    since: datetime
    until: datetime
    projects: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if self.since.tzinfo is None or self.until.tzinfo is None:
            raise InvalidScopeError("since and until must be timezone-aware")
        if self.since >= self.until:
            raise InvalidScopeError(f"since ({self.since.isoformat()}) must be before until ({self.until.isoformat()})")
        if any(not project.strip() for project in self.projects):
            raise InvalidScopeError("project IDs must not be blank")


_PARENT = re.compile(r"^(organizations|folders)/\d+$")


def parse_parent(value: str) -> str:
    """`organizations/123`, `folders/456`, or a bare organization number → the resource name."""
    value = value.strip()
    if value.isdigit():
        return f"organizations/{value}"
    if not _PARENT.match(value):
        raise InvalidScopeError(
            f"{value!r}: expected organizations/<number>, folders/<number> or an organization number"
        )
    return value
