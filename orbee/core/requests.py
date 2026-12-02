"""Server errors counted by the platform: every 5xx a Cloud Run service answered, from Cloud Monitoring.

Logs give the detail of an error but are read up to a limit, newest first: on a noisy service the
count of entries read is a floor. The request_count metric counts every request, so it is exact
whatever the volume, over the metrics retention.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from orbee.core.failures import UnreachableProject

METRICS_RETENTION = timedelta(weeks=6)
"""How far back Cloud Monitoring keeps the Google Cloud metrics: an older window is counted from there."""


@dataclass(frozen=True, slots=True)
class ServerErrorCount:
    """The requests a Cloud Run service answered with one 5xx status in the window."""

    project_id: str
    service: str
    location: str
    status: int
    count: int


@dataclass(frozen=True, slots=True)
class ServerErrorRead:
    """What a metrics source returned: the counts, and the projects whose metrics it could not read."""

    counts: tuple[ServerErrorCount, ...]
    unreachable: tuple[UnreachableProject, ...] = ()


@dataclass(frozen=True, slots=True)
class ServerErrors:
    """The 5xx counts beside a failures report, with their own source and window.

    `since` is later than the report's when the window goes beyond the metrics retention.
    """

    source: str
    since: datetime
    until: datetime
    counts: tuple[ServerErrorCount, ...]
    unreachable: tuple[UnreachableProject, ...] = ()

    @property
    def total(self) -> int:
        return sum(item.count for item in self.counts)

    def requests(self, project: str, service: str, status: int) -> int | None:
        """The exact count for one service and status; None when the project's metrics were not read."""
        if any(item.project_id == project for item in self.unreachable):
            return None
        return sum(
            item.count
            for item in self.counts
            if item.project_id == project and item.service == service and item.status == status
        )


def counted_since(since: datetime, until: datetime) -> datetime:
    """The start of the window the metrics still cover."""
    return max(since, until - METRICS_RETENTION)


def keep(counts: Iterable[ServerErrorCount], workload: str | None) -> tuple[ServerErrorCount, ...]:
    """The counts of the services whose name contains `workload` (any case), most requests first."""
    kept = [item for item in counts if workload is None or workload.lower() in item.service.lower()]
    return tuple(sorted(kept, key=lambda item: (-item.count, item.project_id, item.service, item.status)))


MAX_POINTS = 360
"""Steps per service around an incident: one minute over six hours, coarser beyond."""


def step_for(since: datetime, until: datetime) -> timedelta:
    """One minute, or whole minutes coarse enough to keep MAX_POINTS steps."""
    minutes = max(1, -(-int((until - since).total_seconds()) // (60 * MAX_POINTS)))
    return timedelta(minutes=minutes)


@dataclass(frozen=True, slots=True)
class MetricPoint:
    """One step of a Cloud Run service: requests and 5xx answered, p95 latency, most instances.

    `at` is the end of the step. Latency and instances are None when the service reported none.
    """

    at: datetime
    requests: int = 0
    server_errors: int = 0
    latency_p95_ms: float | None = None
    instances: int | None = None


@dataclass(frozen=True, slots=True)
class Phase:
    """A stretch of steps summed up: before or after the start of an incident."""

    requests_per_minute: float
    server_errors: int
    latency_p95_ms: float | None
    """The highest p95 of its steps."""
    max_instances: int | None


@dataclass(frozen=True, slots=True)
class ServiceMetrics:
    """The metrics of one Cloud Run service around the start of an incident, step by step in time order."""

    project_id: str
    service: str
    since: datetime
    until: datetime
    step: timedelta
    points: tuple[MetricPoint, ...]

    def phase(self, since: datetime, until: datetime) -> Phase | None:
        """The steps ending in (since, until]; None when there is none."""
        points = [point for point in self.points if since < point.at <= until]
        if not points:
            return None
        minutes = max((until - since).total_seconds() / 60, self.step.total_seconds() / 60)
        latencies = [point.latency_p95_ms for point in points if point.latency_p95_ms is not None]
        instances = [point.instances for point in points if point.instances is not None]
        return Phase(
            requests_per_minute=round(sum(point.requests for point in points) / minutes, 1),
            server_errors=sum(point.server_errors for point in points),
            latency_p95_ms=max(latencies, default=None),
            max_instances=max(instances, default=None),
        )

    def errors_start(self, before: datetime, gap: timedelta) -> datetime | None:
        """The start of the run of 5xx steps going on at `before`, or the last one ended before it:
        5xx steps less than `gap` apart are one run. None without any 5xx up to `before`."""
        start: datetime | None = None
        previous: datetime | None = None
        for point in self.points:
            if point.at - self.step >= before:
                break
            if point.server_errors <= 0:
                continue
            if previous is None or point.at - previous > gap:
                start = point.at - self.step
            previous = point.at
        return start

    def failing_from_first_step(self, before: datetime, gap: timedelta) -> bool:
        """The 5xx run at `before` starts at the first step read: it may have started earlier."""
        start = self.errors_start(before, gap)
        return start is not None and start <= self.since
