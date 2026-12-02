"""Cloud Run metrics read from Cloud Monitoring at the source, nothing copied.

`server_errors`: one call per project sums the window into one point per service, location and
status, so the answer is a few rows however many requests failed. `around`: three calls per
service (requests per response class, p95 latency, instances) give one point per step around the
start of an incident. Filters keep the project's own series: a project that scopes others (a
metrics scope) would return theirs too.
"""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from math import ceil

from google.api_core.exceptions import Forbidden, GoogleAPICallError, NotFound
from google.cloud import monitoring_v3
from google.protobuf import duration_pb2, timestamp_pb2

from orbee.adapters._errors import reason
from orbee.core.errors import SourceUnavailableError
from orbee.core.failures import UnreachableProject
from orbee.core.requests import MetricPoint, ServerErrorCount, ServerErrorRead, ServiceMetrics

REQUEST_COUNT = "run.googleapis.com/request_count"
REQUEST_LATENCIES = "run.googleapis.com/request_latencies"
INSTANCE_COUNT = "run.googleapis.com/container/instance_count"
_Aligner = monitoring_v3.Aggregation.Aligner
_Reducer = monitoring_v3.Aggregation.Reducer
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
        return "Cloud Monitoring (Cloud Run request_count, request_latencies, container/instance_count)"

    def server_errors(self, projects: Sequence[str], since: datetime, until: datetime) -> ServerErrorRead:
        with ThreadPoolExecutor(max_workers=self._workers) as pool:
            results = list(pool.map(lambda project: self._read(project, since, until), projects))
        counts = tuple(item for result in results if isinstance(result, list) for item in result)
        unreachable = tuple(result for result in results if isinstance(result, UnreachableProject))
        return ServerErrorRead(counts, unreachable)

    def around(self, project: str, service: str, since: datetime, until: datetime, step: timedelta) -> ServiceMetrics:
        queries = {
            # Requests per response class: the total, and the 5xx among them.
            "requests": (REQUEST_COUNT, _Aligner.ALIGN_SUM, _Reducer.REDUCE_SUM, ["metric.labels.response_code_class"]),
            "latency": (REQUEST_LATENCIES, _Aligner.ALIGN_DELTA, _Reducer.REDUCE_PERCENTILE_95, []),
            # The most instances of each revision and state in the step, added up.
            "instances": (INSTANCE_COUNT, _Aligner.ALIGN_MAX, _Reducer.REDUCE_SUM, []),
        }
        with ThreadPoolExecutor(max_workers=len(queries)) as pool:
            futures = {
                name: pool.submit(self._series, project, service, since, until, step, *query)
                for name, query in queries.items()
            }
            try:
                series = {name: future.result() for name, future in futures.items()}
            except (Forbidden, NotFound) as exc:
                raise SourceUnavailableError(
                    f"cannot read the metrics of {project}: no {_LIST_PERMISSION} on the project"
                ) from exc
            except GoogleAPICallError as exc:
                raise SourceUnavailableError(f"cannot read the metrics of {project}: {reason(exc)}") from exc

        points: dict[datetime, dict[str, float]] = {}
        for item in series["requests"]:
            is_5xx = item.metric.labels.get("response_code_class") == "5xx"
            for point in item.points:
                fields = points.setdefault(point.interval.end_time, {})
                fields["requests"] = fields.get("requests", 0) + point.value.int64_value
                if is_5xx:
                    fields["server_errors"] = fields.get("server_errors", 0) + point.value.int64_value
        for name, field in (("latency", "latency_p95_ms"), ("instances", "instances")):
            for item in series[name]:
                for point in item.points:
                    value = point.value.double_value or point.value.int64_value
                    points.setdefault(point.interval.end_time, {})[field] = value
        return ServiceMetrics(
            project_id=project,
            service=service,
            since=since,
            until=until,
            step=step,
            points=tuple(
                MetricPoint(
                    at=at,
                    requests=int(fields.get("requests", 0)),
                    server_errors=int(fields.get("server_errors", 0)),
                    latency_p95_ms=round(fields["latency_p95_ms"], 1) if "latency_p95_ms" in fields else None,
                    instances=int(fields["instances"]) if "instances" in fields else None,
                )
                for at, fields in sorted(points.items())
            ),
        )

    def _series(
        self,
        project: str,
        service: str,
        since: datetime,
        until: datetime,
        step: timedelta,
        metric: str,
        aligner: monitoring_v3.Aggregation.Aligner,
        reducer: monitoring_v3.Aggregation.Reducer,
        group_by: list[str],
    ) -> list:
        request = monitoring_v3.ListTimeSeriesRequest(
            name=f"projects/{project}",
            filter=_service_filter(metric, project, service),
            interval=monitoring_v3.TimeInterval(start_time=_timestamp(since), end_time=_timestamp(until)),
            aggregation=monitoring_v3.Aggregation(
                alignment_period=duration_pb2.Duration(seconds=int(step.total_seconds())),
                per_series_aligner=aligner,
                cross_series_reducer=reducer,
                group_by_fields=group_by,
            ),
            view=monitoring_v3.ListTimeSeriesRequest.TimeSeriesView.FULL,
        )
        return list(self._client.list_time_series(request=request))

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


def _service_filter(metric: str, project: str, service: str) -> str:
    return (
        f'metric.type="{metric}" AND resource.labels.project_id="{project}" '
        f'AND resource.labels.service_name="{service}"'
    )


def _timestamp(moment: datetime) -> timestamp_pb2.Timestamp:
    stamp = timestamp_pb2.Timestamp()
    stamp.FromDatetime(moment)
    return stamp
