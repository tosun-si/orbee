from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from orbee.core.errors import InvalidChangeEventError
from orbee.core.scope import Scope

_PROJECT_PREFIX = "projects/"

ACTIVITY_TABLE = "cloudaudit_googleapis_com_activity"
"""Table the org-setup log sink writes the Admin Activity audit logs to, in the audit dataset."""


@dataclass(frozen=True, slots=True)
class ChangeEvent:
    """A write to the platform, as recorded by an Admin Activity audit log entry.

    `container` is the resource hierarchy node the entry was written to
    (`projects/my-project`, `folders/123`, `organizations/456`). `actor` is None when the
    log does not name a principal; it is reported as unknown, never guessed.
    """

    timestamp: datetime
    container: str
    service: str
    method: str
    resource_name: str
    actor: str | None
    log_entry_id: str

    def __post_init__(self) -> None:
        if self.timestamp.tzinfo is None:
            raise InvalidChangeEventError("timestamp must be timezone-aware")
        for field_name in ("container", "service", "method", "log_entry_id"):
            if not getattr(self, field_name):
                raise InvalidChangeEventError(f"{field_name} must not be empty")

    @property
    def project_id(self) -> str | None:
        if self.container.startswith(_PROJECT_PREFIX):
            return self.container.removeprefix(_PROJECT_PREFIX)
        return None


@dataclass(frozen=True, slots=True)
class ChangesReport:
    """Changes plus what is needed to interpret them: source, scope, freshness, completeness."""

    source: str
    scope: Scope
    collected_at: datetime
    changes: tuple[ChangeEvent, ...]
    truncated: bool
