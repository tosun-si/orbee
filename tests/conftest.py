"""In-memory fakes of orbee.ports: structural (Protocol) matches, no inheritance needed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from orbee.core.changes import ChangeEvent
from orbee.core.errors import SourceUnavailableError
from orbee.core.failures import Failure, TaskRef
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


class FakeFailureSource:
    description = "fake failure source"

    def __init__(self, failures: list[Failure] | None = None, unreachable: frozenset[str] = frozenset()) -> None:
        self._failures = failures or []
        self._unreachable = unreachable
        self.calls: list[str] = []

    def list_failures(self, project: str, since: datetime, until: datetime, limit: int) -> list[Failure]:
        self.calls.append(project)
        if project in self._unreachable:
            raise SourceUnavailableError(f"no access to the logs of {project}")
        matching = [f for f in self._failures if f.project_id == project and since <= f.timestamp < until]
        return sorted(matching, key=lambda failure: failure.timestamp, reverse=True)[:limit]


DEFAULT_TASK = TaskRef(dag_id="sales_daily", task_id="load_orders", run="scheduled__2026-10-24", try_number=1)


def make_failure(
    minutes_ago: int,
    project: str = "solis-dev",
    *,
    task: TaskRef | None = DEFAULT_TASK,
    source_log: str = "airflow-worker",
    message: str = "Task failed with exception\nTraceback (most recent call last):\n  ...",
    now: datetime = NOW,
) -> Failure:
    return Failure(
        timestamp=now - timedelta(minutes=minutes_ago),
        project_id=project,
        service="composer",
        workload="composer-dev",
        location="europe-west1",
        source_log=source_log,
        message=message,
        log_entry_id=f"failure-{project}-{minutes_ago}",
        task=task,
    )
