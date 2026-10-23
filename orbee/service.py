"""Operations shared by the CLI, the MCP server (later) and the SaaS.

Each function takes the ports it needs as keyword arguments; orbee.wiring binds them to the
GCP adapters. Rules stay in orbee.core, reads go through the ports.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime
from operator import attrgetter

from orbee.core.changes import ChangesReport
from orbee.core.scope import Scope
from orbee.ports import AuditEventSource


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
