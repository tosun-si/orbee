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
