"""Workload failures, read from the logs at the source: Cloud Run, Cloud Composer, BigQuery, and the
requests VPC Service Controls refused."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from operator import attrgetter
from typing import TYPE_CHECKING

from orbee.core.errors import InvalidFailureError
from orbee.core.scope import Scope

if TYPE_CHECKING:
    from orbee.core.requests import ServerErrors

COMPOSER = "composer"
CLOUD_RUN = "cloud_run"
BIGQUERY = "bigquery"
VPC_SC = "vpc_sc"
SERVICES = (CLOUD_RUN, BIGQUERY, COMPOSER, VPC_SC)

_DAG_PROCESSOR_LOG = "airflow-dag-processor-manager"
_DAG_IMPORT_MARKERS = ("Broken DAG", "Failed to import")
_CLOUD_RUN_REQUESTS_LOG = "run.googleapis.com/requests"
_CLOUD_RUN_SYSTEM_LOG = "run.googleapis.com/varlog/system"


class FailureKind(StrEnum):
    TASK = "task"
    """Airflow: a task attempt logged an error."""
    DAG_IMPORT = "dag_import"
    """Airflow: a DAG file could not be parsed, none of its runs are scheduled."""
    COMPONENT = "component"
    """Airflow: the scheduler, triggerer or another component logged an error that names no task."""
    REQUEST = "request"
    """Cloud Run: a request answered with a 5xx status."""
    CONTAINER = "container"
    """Cloud Run: the platform reported the container failing (crash, memory limit, startup probe)."""
    APPLICATION = "application"
    """Cloud Run: the application logged an error."""
    JOB_EXECUTION = "job_execution"
    """Cloud Run: an error during a job execution."""
    JOB = "job"
    """BigQuery: a job failed while running, or was refused when submitted."""
    DENIED = "denied"
    """VPC Service Controls: a service perimeter refused a request (enforced, not dry run)."""


@dataclass(frozen=True, slots=True)
class TaskRef:
    """The Airflow task attempt an entry belongs to. `run` is the run ID, or the logical date without one."""

    dag_id: str
    task_id: str
    run: str | None = None
    try_number: int | None = None


@dataclass(frozen=True, slots=True)
class Failure:
    """One error entry written by a workload.

    `service` is the product (`composer`, `cloud_run`, `bigquery`, `vpc_sc`), `workload` the
    environment, service or job name (for BigQuery and VPC Service Controls, the principal that
    made the call), `source_log` the log it was written to (`airflow-worker`,
    `run.googleapis.com/requests`...). `task` is set for Airflow task entries, `execution` for
    Cloud Run job entries, `http_status` for Cloud Run request entries, `perimeter` for the
    requests a service perimeter refused.
    """

    timestamp: datetime
    project_id: str
    service: str
    workload: str
    location: str
    source_log: str
    kind: FailureKind
    message: str
    log_entry_id: str
    task: TaskRef | None = None
    execution: str | None = None
    http_status: int | None = None
    perimeter: str | None = None

    def __post_init__(self) -> None:
        if self.timestamp.tzinfo is None:
            raise InvalidFailureError("timestamp must be timezone-aware")
        for field_name in ("project_id", "service", "workload", "source_log", "log_entry_id"):
            if not getattr(self, field_name):
                raise InvalidFailureError(f"{field_name} must not be empty")

    @property
    def headline(self) -> str:
        """First non-blank line of the message: the error, without its traceback."""
        return next((line.strip() for line in self.message.splitlines() if line.strip()), "")

    @property
    def subject(self) -> str:
        """What failed, in a few words: `dag.task`, a job execution, `HTTP 503`, a BigQuery job, the
        perimeter that refused a request, or the log."""
        if self.kind is FailureKind.JOB:
            return "BigQuery job"
        if self.kind is FailureKind.DENIED:
            return f"perimeter {self.perimeter or 'unknown'}"
        if self.task is not None:
            return f"{self.task.dag_id}.{self.task.task_id}"
        if self.execution is not None:
            return self.execution
        if self.http_status is not None:
            return f"HTTP {self.http_status}"
        return self.source_log


def composer_kind(task: TaskRef | None, source_log: str, message: str) -> FailureKind:
    if task is not None:
        return FailureKind.TASK
    if source_log == _DAG_PROCESSOR_LOG or any(marker in message for marker in _DAG_IMPORT_MARKERS):
        return FailureKind.DAG_IMPORT
    return FailureKind.COMPONENT


def cloud_run_kind(source_log: str, execution: str | None) -> FailureKind:
    if execution is not None:
        return FailureKind.JOB_EXECUTION
    if source_log == _CLOUD_RUN_REQUESTS_LOG:
        return FailureKind.REQUEST
    if source_log == _CLOUD_RUN_SYSTEM_LOG:
        return FailureKind.CONTAINER
    return FailureKind.APPLICATION


@dataclass(frozen=True, slots=True)
class FailureGroup:
    """The error entries of one failure: a task run, a job execution, a status, or a recurring error."""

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
class FailureRead:
    """What a source returned for a set of projects: failures, projects it could not read, cut projects."""

    failures: tuple[Failure, ...]
    unreachable: tuple[UnreachableProject, ...] = ()
    truncated_projects: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class FailureFilter:
    """Narrows the failures to one product, one kind, and workloads whose name contains a text (any case)."""

    service: str | None = None
    kind: FailureKind | None = None
    workload: str | None = None

    def __post_init__(self) -> None:
        if self.service is not None and self.service not in SERVICES:
            raise InvalidFailureError(f"unknown service {self.service!r}: expected {', '.join(SERVICES)}")
        if self.workload is not None and not self.workload.strip():
            raise InvalidFailureError("the workload filter must not be blank")

    def matches(self, failure: Failure) -> bool:
        return (
            (self.service is None or failure.service == self.service)
            and (self.kind is None or failure.kind is self.kind)
            and (self.workload is None or self.workload.lower() in failure.workload.lower())
        )


NO_FAILURE_FILTER = FailureFilter()


@dataclass(frozen=True, slots=True)
class FailuresReport:
    """Failures plus what is needed to interpret them: source, scope, freshness, blind spots, completeness.

    `discovered_under` is the organization or folder the projects were listed from, None when
    they were named by the caller. `server_errors` holds the exact 5xx counts of the Cloud Run
    services when a metrics source was read, None otherwise.
    """

    source: str
    scope: Scope
    collected_at: datetime
    groups: tuple[FailureGroup, ...]
    unreachable: tuple[UnreachableProject, ...]
    truncated_projects: tuple[str, ...]
    discovered_under: str | None = None
    match: FailureFilter = NO_FAILURE_FILTER
    server_errors: ServerErrors | None = None

    @property
    def complete(self) -> bool:
        return not self.unreachable and not self.truncated_projects


def group_failures(failures: Iterable[Failure]) -> tuple[FailureGroup, ...]:
    """One group per task run, job execution, HTTP status, or perimeter and error headline; most recent first."""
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
    base = (failure.project_id, failure.service, failure.workload, failure.kind)
    if failure.task is not None:
        return (*base, failure.task.dag_id, failure.task.task_id, failure.task.run or "")
    if failure.execution is not None or failure.http_status is not None:
        return (*base, failure.subject)
    if failure.perimeter is not None:
        return (*base, failure.perimeter, failure.headline)
    return (*base, failure.source_log, failure.headline)
