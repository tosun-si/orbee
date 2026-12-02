"""5xx counts read from Cloud Monitoring at the source: the Cloud Run request_count metric, nothing copied.

One call per project sums the window into one point per service, location and status, so the
answer is a few rows however many requests failed. The filter keeps the project's own series: a
project that scopes others (a metrics scope) would return theirs too.
"""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from math import ceil

from google.api_core.exceptions import Forbidden, GoogleAPICallError, NotFound
from google.cloud import monitoring_v3
from google.protobuf import duration_pb2, timestamp_pb2

from orbee.adapters._errors import reason
from orbee.core.failures import UnreachableProject
from orbee.core.requests import ServerErrorCount, ServerErrorRead

REQUEST_COUNT = "run.googleapis.com/request_count"
_LIST_PERMISSION = "monitoring.timeSeries.list"
_GROUP_BY = (
    "resource.labels.service_name",
    "resource.labels.location",
    "metric.labels.response_code",
)


def build_server_errors_filter(project: str) -> str:
    return (
        f'metric.type="{REQUEST_COUNT}" AND metric.labels.response_code_class="5xx" '
        f'AND resource.labels.project_id="{project}"'
    )


class CloudMonitoringRequestMetrics:
    def __init__(self, client: monitoring_v3.MetricServiceClient, workers: int = 8) -> None:
        self._client = client
        self._workers = workers

    @property
    def description(self) -> str:
        return f"Cloud Monitoring ({REQUEST_COUNT}, 5xx)"

    def server_errors(self, projects: Sequence[str], since: datetime, until: datetime) -> ServerErrorRead:
        with ThreadPoolExecutor(max_workers=self._workers) as pool:
            results = list(pool.map(lambda project: self._read(project, since, until), projects))
        counts = tuple(item for result in results if isinstance(result, list) for item in result)
        unreachable = tuple(result for result in results if isinstance(result, UnreachableProject))
        return ServerErrorRead(counts, unreachable)

    def _read(self, project: str, since: datetime, until: datetime) -> list[ServerErrorCount] | UnreachableProject:
        seconds = max(60, ceil((until - since).total_seconds()))
        request = monitoring_v3.ListTimeSeriesRequest(
            name=f"projects/{project}",
            filter=build_server_errors_filter(project),
            interval=monitoring_v3.TimeInterval(start_time=_timestamp(since), end_time=_timestamp(until)),
            aggregation=monitoring_v3.Aggregation(
                # One period over the whole window: one point per series, the window's total.
                alignment_period=duration_pb2.Duration(seconds=seconds),
                per_series_aligner=monitoring_v3.Aggregation.Aligner.ALIGN_SUM,
                cross_series_reducer=monitoring_v3.Aggregation.Reducer.REDUCE_SUM,
                group_by_fields=list(_GROUP_BY),
            ),
            view=monitoring_v3.ListTimeSeriesRequest.TimeSeriesView.FULL,
        )
        try:
            series = list(self._client.list_time_series(request=request))
        except (Forbidden, NotFound):
            # Monitoring answers the same for a missing permission and a missing project.
            return UnreachableProject(project, f"cannot read its metrics: no {_LIST_PERMISSION} on the project")
        except GoogleAPICallError as exc:
            return UnreachableProject(project, f"cannot read its metrics: {reason(exc)}")
        counts = []
        for item in series:
            total = sum(point.value.int64_value for point in item.points)
            code = item.metric.labels.get("response_code", "")
            if total and code.isdigit():
                counts.append(
                    ServerErrorCount(
                        project_id=project,
                        service=item.resource.labels.get("service_name", "unknown"),
                        location=item.resource.labels.get("location", ""),
                        status=int(code),
                        count=total,
                    )
                )
        return counts


def _timestamp(moment: datetime) -> timestamp_pb2.Timestamp:
    stamp = timestamp_pb2.Timestamp()
    stamp.FromDatetime(moment)
    return stamp
