from __future__ import annotations

from datetime import datetime, timedelta
from io import StringIO
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import PermissionDenied
from rich.console import Console

from orbee import payloads, render, service
from orbee.adapters.cloud_monitoring import CloudMonitoringRequestMetrics
from orbee.core.errors import SourceUnavailableError
from orbee.core.incident import EPISODE_GAP, MAX_METRIC_SERVICES, metric_services, split_episodes
from orbee.core.requests import MAX_POINTS, MetricPoint, ServiceMetrics, step_for
from tests.conftest import (
    NOW,
    FakeAuditEventSource,
    FakeFailureSource,
    FakeRequestMetrics,
    make_failure,
    make_run_failure,
)

PROJECT = "solis-dev"
MINUTE = timedelta(minutes=1)


def _clock():
    return NOW


def _at(minutes_ago: int) -> datetime:
    return NOW - timedelta(minutes=minutes_ago)


def _point(minutes_ago: int, requests: int = 100, errors: int = 0, p95: float | None = 80.0, instances: int = 2):
    return MetricPoint(_at(minutes_ago), requests, errors, p95, instances)


def _series(points: list[MetricPoint], since_minutes: int = 120, until_minutes: int = 0) -> ServiceMetrics:
    return ServiceMetrics(PROJECT, "checkout", _at(since_minutes), _at(until_minutes), MINUTE, tuple(points))


class TestServiceMetrics:
    @pytest.mark.parametrize(
        ("hours", "minutes"),
        [
            # --- Case 1: up to six hours, one minute ---
            (2, 1),
            (6, 1),
            # --- Case 2: longer, coarse enough for MAX_POINTS steps ---
            (7, 2),
            (24 * 7, 28),
        ],
    )
    def test_given_a_window_when_sizing_steps_then_keeps_at_most_max_points(self, hours: int, minutes: int) -> None:
        # when
        step = step_for(NOW - timedelta(hours=hours), NOW)

        # then
        assert step == timedelta(minutes=minutes)
        assert timedelta(hours=hours) / step <= MAX_POINTS

    def test_given_steps_when_summing_a_phase_then_gives_rate_errors_worst_p95_and_most_instances(self) -> None:
        # given
        metrics = _series([_point(30, 60, 0, 80.0, 2), _point(20, 120, 30, 2400.0, 6), _point(10, 0, 0, None, 0)])

        # when
        phase = metrics.phase(_at(30), _at(0))

        # then: the step ending at the start is before it, (since, until] is after
        assert phase is not None
        assert (phase.requests_per_minute, phase.server_errors) == (4.0, 30)
        assert (phase.latency_p95_ms, phase.max_instances) == (2400.0, 6)
        assert metrics.phase(_at(60), _at(31)) is None

    def test_given_5xx_runs_when_finding_the_start_then_returns_the_run_going_on_at_the_first_failure(self) -> None:
        # given: an old run, a quiet hour, then a run starting 12 min before the first failure logged
        metrics = _series(
            [_point(110, errors=5), _point(105, errors=2), _point(42, errors=1), _point(35, errors=3), _point(30)]
        )

        # when
        start = metrics.errors_start(_at(30) + MINUTE, EPISODE_GAP)

        # then
        assert start == _at(43)
        assert metrics.failing_from_first_step(_at(30) + MINUTE, EPISODE_GAP) is False

    def test_given_5xx_from_the_first_step_when_finding_the_start_then_flags_an_earlier_start(self) -> None:
        # given
        metrics = _series([_point(119, errors=4), _point(100, errors=4), _point(80, errors=1)])

        # then
        assert metrics.errors_start(_at(80) + MINUTE, EPISODE_GAP) == _at(120)
        assert metrics.failing_from_first_step(_at(80) + MINUTE, EPISODE_GAP) is True

    def test_given_no_5xx_before_the_failure_when_finding_the_start_then_has_none(self) -> None:
        assert _series([_point(50), _point(20, errors=9)]).errors_start(_at(30), EPISODE_GAP) is None


class TestMetricServices:
    def test_given_an_episode_when_picking_services_then_keeps_cloud_run_services_most_failing_first(self) -> None:
        # given: Composer and a Cloud Run job are left out
        failures = [
            make_run_failure(10, workload="search"),
            *[make_run_failure(minutes, workload="checkout") for minutes in (11, 12, 13)],
            make_run_failure(14, workload="etl", execution="etl-abc", source_log="run.googleapis.com/stderr"),
            make_failure(15),
            *[make_run_failure(minutes, workload=f"svc{minutes}") for minutes in (16, 17, 18)],
        ]

        # when
        services = metric_services(split_episodes(failures)[0])

        # then
        assert services[:2] == ("checkout", "search")
        assert len(services) == MAX_METRIC_SERVICES
        assert "etl" not in services and "composer-dev" not in services


def _investigate(metrics, failures=None, **kwargs):
    return service.investigate_incident(
        PROJECT,
        NOW - timedelta(hours=8),
        failure_source=FakeFailureSource(failures or [make_run_failure(30, workload="checkout")]),
        audit=FakeAuditEventSource(),
        clock=_clock,
        metrics=metrics,
        **kwargs,
    )


class TestInvestigateIncident:
    def test_given_metrics_when_investigating_then_reads_them_around_the_start(self) -> None:
        # given: 5xx in the metrics 6 min before the first failure logged
        points = [_point(minutes) for minutes in range(80, 36, -1)]
        points += [_point(minutes, errors=20, p95=3000.0, instances=9) for minutes in range(36, 0, -1)]
        metrics = FakeRequestMetrics(points={"checkout": points})

        # when
        report = _investigate(metrics)

        # then
        assert metrics.around_calls == [(PROJECT, "checkout", _at(90), _at(0), MINUTE)]
        (item,) = report.metrics_at_start()
        assert item.errors_start == _at(37)
        assert item.before is not None and item.before.server_errors == 140
        assert item.after is not None and item.after.latency_p95_ms == 3000.0
        assert report.metrics_source == "fake metrics"

    def test_given_an_uncertain_start_when_investigating_then_reads_from_the_window_first_failure(self) -> None:
        # given: the failures are cut, the window's first failure is 5 h ago
        failures = [make_run_failure(minutes, workload="checkout") for minutes in range(300, 0, -1)]
        metrics = FakeRequestMetrics(points={"checkout": []})

        # when
        report = _investigate(metrics, failures, failure_limit=10)

        # then
        assert report.start_uncertain is True
        ((_, _, since, until, step),) = metrics.around_calls
        assert since == _at(300) - timedelta(hours=1)
        assert until == _at(0)
        assert step == MINUTE

    def test_given_unreadable_metrics_when_investigating_then_answers_and_says_why(self) -> None:
        # when
        report = _investigate(FakeRequestMetrics(unreachable=frozenset({PROJECT})))

        # then
        assert report.metrics == ()
        assert report.metrics_errors == ("checkout: cannot read the metrics of solis-dev",)
        assert report.leads == () and report.episode is not None
        assert "metrics of checkout: cannot read the metrics of solis-dev" in payloads._not_checked(report)

    def test_given_no_cloud_run_service_when_investigating_then_reads_no_metrics(self) -> None:
        # given
        metrics = FakeRequestMetrics()

        # when
        report = _investigate(metrics, [make_failure(30)])

        # then
        assert (metrics.around_calls, report.metrics) == ([], ())


class TestPayloadAndRender:
    def _report(self):
        points = [_point(minutes) for minutes in range(90, 37, -1)]
        points += [_point(minutes, errors=20, p95=3000.0, instances=9) for minutes in range(37, 0, -1)]
        return _investigate(FakeRequestMetrics(points={"checkout": points}))

    def test_given_metrics_when_building_the_payload_then_summarizes_and_keeps_the_steps_closest_to_the_start(
        self,
    ) -> None:
        # when
        payload = payloads.incident(self._report(), max_points=10)

        # then
        (item,) = payload["metrics"]["services"]
        assert item["errors_start"] == _at(38).isoformat()
        assert item["before"]["server_errors"] == 160
        assert item["after"] == {
            "requests_per_minute": 96.7,
            "server_errors": 580,
            "latency_p95_ms": 3000.0,
            "max_instances": 9,
        }
        assert len(item["points"]) == 10
        assert item["points_cut"] and item["steps_read"] > len(item["points"])
        assert item["points"][0][0] < _at(30).isoformat() < item["points"][-1][0]
        assert payload["sources"][-1] == "fake metrics"

    def test_given_no_metrics_source_when_building_the_payload_then_says_metrics_were_not_checked(self) -> None:
        # when
        payload = payloads.incident(_investigate(None))

        # then
        assert payload["metrics"] is None
        assert "metrics: requests, latency, instances, CPU, memory" in payload["not_checked"]

    def test_given_metrics_when_rendering_then_shows_before_after_and_the_5xx_start(self) -> None:
        # when
        out = StringIO()
        render.incident_table(self._report(), Console(file=out, width=200, color_system=None))
        text = out.getvalue()

        # then
        assert "Metrics  checkout" in text
        assert "after the start   96.7 req/min · 580 5xx · p95 3,000 ms · 9 instances max" in text
        assert "5xx started" in text and "8 min before the first failure logged" in text


class _Client:
    def __init__(self, error: Exception | None = None) -> None:
        self._error = error
        self.filters: list[str] = []

    def list_time_series(self, request):
        self.filters.append(request.filter)
        if self._error is not None:
            raise self._error
        end = SimpleNamespace(end_time=NOW)
        if "request_count" in request.filter:
            return [
                SimpleNamespace(
                    metric=SimpleNamespace(labels={"response_code_class": code}),
                    points=[SimpleNamespace(interval=end, value=SimpleNamespace(int64_value=n, double_value=0.0))],
                )
                for code, n in (("2xx", 90), ("5xx", 10))
            ]
        value = (
            SimpleNamespace(double_value=812.4, int64_value=0)
            if "latencies" in request.filter
            else SimpleNamespace(double_value=0.0, int64_value=3)
        )
        return [SimpleNamespace(metric=SimpleNamespace(labels={}), points=[SimpleNamespace(interval=end, value=value)])]


class TestAdapterAround:
    def test_given_series_when_reading_around_then_merges_them_per_step(self) -> None:
        # given
        client = _Client()

        # when
        metrics = CloudMonitoringRequestMetrics(client).around(PROJECT, "checkout", _at(60), NOW, MINUTE)

        # then
        assert metrics.points == (MetricPoint(NOW, 100, 10, 812.4, 3),)
        assert all('resource.labels.service_name="checkout"' in item for item in client.filters)
        assert len(client.filters) == 3

    def test_given_no_permission_when_reading_around_then_raises_with_the_reason(self) -> None:
        with pytest.raises(SourceUnavailableError, match=r"monitoring\.timeSeries\.list"):
            CloudMonitoringRequestMetrics(_Client(PermissionDenied("denied"))).around(
                PROJECT, "checkout", _at(60), NOW, MINUTE
            )
