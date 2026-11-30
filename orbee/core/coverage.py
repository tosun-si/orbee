"""Coverage: which projects Orbee sees, and through which source it cannot see them."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime

from orbee.core.scope import Scope


@dataclass(frozen=True, slots=True)
class ProjectRef:
    """An active project listed under the organization or folder."""

    project_id: str
    display_name: str = ""


@dataclass(frozen=True, slots=True)
class ProjectCoverage:
    """What Orbee knows about one project.

    `listed` is False for a project seen in the audit logs but not listed under the parent:
    usually a folder you cannot browse. `last_change` is None when no change was recorded in
    the window: a quiet project, not a blind spot. `logs_error` is None when its logs can be read.
    """

    project_id: str
    display_name: str
    listed: bool
    last_change: datetime | None
    logs_error: str | None

    @property
    def blind_spot(self) -> bool:
        return not self.listed or self.logs_error is not None


@dataclass(frozen=True, slots=True)
class CoverageReport:
    """Projects under a parent, each with what each source can see of it.

    `audit_error` is set when the audit logs could not be read: every `last_change` is then
    unknown, not absent, and projects only the audit logs know about are missing.
    """

    parent: str
    sources: tuple[str, ...]
    scope: Scope
    collected_at: datetime
    projects: tuple[ProjectCoverage, ...]
    audit_error: str | None = None

    @property
    def blind_spots(self) -> tuple[ProjectCoverage, ...]:
        return tuple(project for project in self.projects if project.blind_spot)

    @property
    def complete(self) -> bool:
        return self.audit_error is None and not self.blind_spots


def build_coverage(
    listed: Iterable[ProjectRef],
    last_changes: Mapping[str, datetime],
    logs_errors: Mapping[str, str],
) -> tuple[ProjectCoverage, ...]:
    """One entry per listed project, plus the projects only the audit logs know about; sorted by ID."""
    refs = {ref.project_id: ref for ref in listed}
    entries = [
        ProjectCoverage(
            project_id=project_id,
            display_name=refs[project_id].display_name if project_id in refs else "",
            listed=project_id in refs,
            last_change=last_changes.get(project_id),
            logs_error=logs_errors.get(project_id),
        )
        for project_id in refs.keys() | last_changes.keys()
    ]
    return tuple(sorted(entries, key=lambda entry: entry.project_id))
