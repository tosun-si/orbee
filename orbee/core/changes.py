from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from orbee.core.errors import InvalidChangeEventError, InvalidScopeError
from orbee.core.failures import UnreachableProject
from orbee.core.scope import Scope

_PROJECT_PREFIX = "projects/"

ACTIVITY_TABLE = "cloudaudit_googleapis_com_activity"
"""Table the org-setup log sink writes the Admin Activity audit logs to, in the audit dataset."""


NOT_CHANGES = (
    "google.cloud.apigee.v1.RuntimeService.ReportInstanceStatus",
    "cloudsql.instances.connect",
    "google.longrunning.Operations.GetOperation",
)
"""Admin Activity methods that change nothing: status heartbeats, connections, operation polls.

Left out at the source: on a real organization they are most of the entries (Apigee alone
reports its status every few seconds) and would push the changes out of the limit.
"""


class AuditSource(StrEnum):
    """Where the Admin Activity audit logs are read."""

    LOGGING = "logging"
    """Cloud Logging, at the source: kept 400 days by Google in every project, no setup."""
    BIGQUERY = "bigquery"
    """The BigQuery dataset the org-setup sink exports to: SQL, longer retention, history from the setup on."""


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
class ChangeFilter:
    """Narrows the changes to those whose method, resource name and actor contain these texts (any case).

    `method="UpdateProject"`, `resource="gb-fac-solis"`, `actor="alice@"`: every field set must match.
    """

    method: str | None = None
    resource: str | None = None
    actor: str | None = None

    def __post_init__(self) -> None:
        for field_name in ("method", "resource", "actor"):
            value = getattr(self, field_name)
            if value is not None and not value.strip():
                raise InvalidScopeError(f"the {field_name} filter must not be blank")

    @property
    def is_empty(self) -> bool:
        return self.method is None and self.resource is None and self.actor is None

    def matches(self, change: ChangeEvent) -> bool:
        return all(
            expected is None or expected.lower() in (value or "").lower()
            for expected, value in (
                (self.method, change.method),
                (self.resource, change.resource_name),
                (self.actor, change.actor),
            )
        )


NO_FILTER = ChangeFilter()


@dataclass(frozen=True, slots=True)
class ChangesReport:
    """Changes plus what is needed to interpret them: source, scope, freshness, completeness.

    `discovered_under` is the organization or folder the projects were listed from, None when
    they were named by the caller or the source covers the parent as a whole. `unreachable`
    projects could not be read: their changes are unknown, not absent.
    """

    source: str
    scope: Scope
    collected_at: datetime
    changes: tuple[ChangeEvent, ...]
    truncated: bool
    unreachable: tuple[UnreachableProject, ...] = ()
    discovered_under: str | None = None
    match: ChangeFilter = NO_FILTER

    @property
    def complete(self) -> bool:
        return not self.truncated and not self.unreachable
