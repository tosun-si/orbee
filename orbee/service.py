"""Operations shared by the CLI, the MCP server (later) and the SaaS.

Each function takes the ports it needs as keyword arguments; orbee.wiring binds them to the
GCP adapters. Rules stay in orbee.core, reads go through the ports.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime
from operator import attrgetter

from orbee.core.changes import ChangesReport
from orbee.core.errors import InvalidScopeError, SourceUnavailableError
from orbee.core.failures import Failure, FailuresReport, UnreachableProject, group_failures
from orbee.core.scope import Scope
from orbee.ports import AuditEventSource, FailureSource


def list_changes(
    since: datetime,
    projects: Iterable[str] = (),
    limit: int = 200,
    *,
    source: AuditEventSource,
    clock: Callable[[], datetime],
) -> ChangesReport:
    """What changed on the platform from `since` until now, most recent first."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    collected_at = clock()
    scope = Scope(since=since, until=collected_at, projects=frozenset(projects))
    # One extra row tells a complete answer from a cut one.
    events = sorted(source.list_changes(scope, limit=limit + 1), key=attrgetter("timestamp"), reverse=True)
    return ChangesReport(
        source=source.description,
        scope=scope,
        collected_at=collected_at,
        changes=tuple(events[:limit]),
        truncated=len(events) > limit,
    )


def list_failures(
    since: datetime,
    projects: Iterable[str],
    limit: int = 500,
    *,
    source: FailureSource,
    clock: Callable[[], datetime],
) -> FailuresReport:
    """What failed in the projects from `since` until now, grouped by task run or component error.

    Logs are read at the source, project by project: a project that cannot be read is reported
    as unreachable, never as healthy, and the operation fails when none can be read. `limit`
    bounds the error entries read per project.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")
    collected_at = clock()
    scope = Scope(since=since, until=collected_at, projects=frozenset(projects))
    if not scope.projects:
        raise InvalidScopeError("failures are read at the source, project by project: name at least one project")

    failures: list[Failure] = []
    unreachable: list[UnreachableProject] = []
    truncated: list[str] = []
    for project in sorted(scope.projects):
        try:
            # One extra entry tells a complete answer from a cut one.
            entries = source.list_failures(project, scope.since, scope.until, limit=limit + 1)
        except SourceUnavailableError as exc:
            unreachable.append(UnreachableProject(project_id=project, reason=str(exc)))
            continue
        if len(entries) > limit:
            truncated.append(project)
            entries = sorted(entries, key=attrgetter("timestamp"), reverse=True)[:limit]
        failures.extend(entries)

    if len(unreachable) == len(scope.projects):
        raise SourceUnavailableError("; ".join(f"{item.project_id}: {item.reason}" for item in unreachable))
    return FailuresReport(
        source=source.description,
        scope=scope,
        collected_at=collected_at,
        groups=group_failures(failures),
        unreachable=tuple(unreachable),
        truncated_projects=tuple(truncated),
    )
