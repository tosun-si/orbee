"""Workload failures, read from the workloads' own logs at the source. Cloud Composer (Airflow) first."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from operator import attrgetter

from orbee.core.errors import InvalidFailureError
from orbee.core.scope import Scope

_DAG_PROCESSOR_LOG = "airflow-dag-processor-manager"
_DAG_IMPORT_MARKERS = ("Broken DAG", "Failed to import")


class FailureKind(StrEnum):
    TASK = "task"
    """A task attempt logged an error."""
    DAG_IMPORT = "dag_import"
    """A DAG file could not be parsed: none of its runs are scheduled."""
    COMPONENT = "component"
    """The scheduler, triggerer or another component logged an error that names no task."""


@dataclass(frozen=True, slots=True)
class TaskRef:
    """The task attempt an entry belongs to. `run` is the run ID, or the logical date when the log has no run ID."""

    dag_id: str
    task_id: str
    run: str | None = None
    try_number: int | None = None


@dataclass(frozen=True, slots=True)
class Failure:
    """One error entry written by a workload.

    `workload` is the Composer environment name, `source_log` the log it was written to
    (`airflow-worker`, `airflow-scheduler`...). `task` is None for entries that name no task.
    """

    timestamp: datetime
    project_id: str
    service: str
    workload: str
    location: str
    source_log: str
    message: str
    log_entry_id: str
    task: TaskRef | None = None

    def __post_init__(self) -> None:
        if self.timestamp.tzinfo is None:
            raise InvalidFailureError("timestamp must be timezone-aware")
        for field_name in ("project_id", "service", "workload", "source_log", "log_entry_id"):
            if not getattr(self, field_name):
                raise InvalidFailureError(f"{field_name} must not be empty")

    @property
    def kind(self) -> FailureKind:
        if self.task is not None:
            return FailureKind.TASK
        if self.source_log == _DAG_PROCESSOR_LOG or any(marker in self.message for marker in _DAG_IMPORT_MARKERS):
            return FailureKind.DAG_IMPORT
        return FailureKind.COMPONENT

    @property
    def headline(self) -> str:
        """First non-blank line of the message: the error, without its traceback."""
        return next((line.strip() for line in self.message.splitlines() if line.strip()), "")


@dataclass(frozen=True, slots=True)
class FailureGroup:
    """The error entries of one failure: one task run, or one recurring component error."""

    latest: Failure
    first_seen: datetime
    count: int

    @property
    def last_seen(self) -> datetime:
        return self.latest.timestamp


@dataclass(frozen=True, slots=True)
class UnreachableProject:
    """A project whose logs could not be read: its failures are unknown, not absent."""

    project_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class FailuresReport:
    """Failures plus what is needed to interpret them: source, scope, freshness, blind spots, completeness."""

    source: str
    scope: Scope
    collected_at: datetime
    groups: tuple[FailureGroup, ...]
    unreachable: tuple[UnreachableProject, ...]
    truncated_projects: tuple[str, ...]

    @property
    def complete(self) -> bool:
        return not self.unreachable and not self.truncated_projects


def group_failures(failures: Iterable[Failure]) -> tuple[FailureGroup, ...]:
    """One group per task run (every attempt), or per component error headline; most recent first."""
    buckets: dict[tuple[str, ...], list[Failure]] = {}
    for failure in failures:
        buckets.setdefault(_group_key(failure), []).append(failure)
    groups = [
        FailureGroup(
            latest=max(entries, key=attrgetter("timestamp")),
            first_seen=min(entry.timestamp for entry in entries),
            count=len(entries),
        )
        for entries in buckets.values()
    ]
    return tuple(sorted(groups, key=attrgetter("last_seen"), reverse=True))


def _group_key(failure: Failure) -> tuple[str, ...]:
    base = (failure.project_id, failure.service, failure.workload)
    if failure.task is not None:
        return (*base, FailureKind.TASK, failure.task.dag_id, failure.task.task_id, failure.task.run or "")
    return (*base, failure.kind, failure.source_log, failure.headline)
