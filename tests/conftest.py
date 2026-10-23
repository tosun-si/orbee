"""In-memory fakes of orbee.ports: structural (Protocol) matches, no inheritance needed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from orbee.core.changes import ChangeEvent
from orbee.core.errors import SourceUnavailableError
from orbee.core.scope import Scope

NOW = datetime(2026, 10, 24, 8, 0, tzinfo=UTC)


class FakeAuditEventSource:
    description = "fake audit source"

    def __init__(self, events: list[ChangeEvent] | None = None, unavailable: bool = False) -> None:
        self._events = events or []
        self._unavailable = unavailable

    def list_changes(self, scope: Scope, limit: int) -> list[ChangeEvent]:
        if self._unavailable:
            raise SourceUnavailableError("fake source is down")
        matching = [
            event
            for event in self._events
            if scope.since <= event.timestamp < scope.until
            and (not scope.projects or event.project_id in scope.projects)
        ]
        return sorted(matching, key=lambda event: event.timestamp, reverse=True)[:limit]


def make_event(minutes_ago: int, project: str = "solis-dev", now: datetime = NOW) -> ChangeEvent:
    return ChangeEvent(
        timestamp=now - timedelta(minutes=minutes_ago),
        container=f"projects/{project}",
        service="run.googleapis.com",
        method="google.cloud.run.v2.Services.UpdateService",
        resource_name=f"projects/{project}/locations/europe-west1/services/api",
        actor="alice@example.com",
        log_entry_id=f"entry-{project}-{minutes_ago}",
    )
