from __future__ import annotations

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
