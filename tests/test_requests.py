from __future__ import annotations

from datetime import timedelta
from io import StringIO
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import PermissionDenied, ServiceUnavailable
from rich.console import Console

from orbee import payloads, render, service
from orbee.adapters.cloud_monitoring import CloudMonitoringRequestMetrics, build_server_errors_filter
from orbee.core.brief import UNASSIGNED, parse_ownership
from orbee.core.failures import COMPOSER, NO_FAILURE_FILTER, FailureFilter, FailureKind, UnreachableProject
from orbee.core.requests import METRICS_RETENTION, ServerErrors, counted_since, keep
from tests.conftest import (
    NOW,
    FakeAuditEventSource,
    FakeFailureSource,
    FakeProjectDirectory,
    FakeRequestMetrics,
    make_count,
    make_run_failure,
)


def _clock():
    return NOW


def _failures(match: FailureFilter = NO_FAILURE_FILTER, metrics=None, limit: int = 500, since=NOW - timedelta(hours=1)):
    return service.list_failures(
        since,
        ["solis-dev", "solis-prd"],
        limit,
        source=FakeFailureSource([make_run_failure(minutes) for minutes in (5, 10, 15)]),
        clock=_clock,
        match=match,
        metrics=metrics,
    )


class TestCore:
    def test_given_a_window_beyond_retention_when_counting_then_starts_at_the_retention(self) -> None:
        assert counted_since(NOW - timedelta(weeks=10), NOW) == NOW - METRICS_RETENTION
        assert counted_since(NOW - timedelta(days=1), NOW) == NOW - timedelta(days=1)

    def test_given_a_workload_when_keeping_then_matches_any_case_and_ranks_most_requests_first(self) -> None:
        # given
        counts = [make_count(service="api", count=10), make_count(service="API-v2", count=50), make_count("x", "web")]

        # when
        kept = keep(counts, "api")

        # then
        assert [(item.service, item.count) for item in kept] == [("API-v2", 50), ("api", 10)]

    def test_given_an_unreachable_project_when_asking_a_count_then_it_is_unknown_not_zero(self) -> None:
        # given
        counted = ServerErrors(
            "m", NOW, NOW, (make_count(count=7),), (UnreachableProject("solis-prd", "no permission"),)
        )

        # then
        assert counted.requests("solis-dev", "api", 503) == 7
        assert counted.requests("solis-dev", "api", 500) == 0
        assert counted.requests("solis-prd", "api", 503) is None
        assert counted.total == 7


class TestListFailures:
    def test_given_metrics_when_listing_then_counts_the_5xx_over_the_same_window(self) -> None:
        # given
        metrics = FakeRequestMetrics([make_count(count=18532), make_count("solis-prd", "web", 500, 3)])

        # when
        report = _failures(metrics=metrics)

        # then
        assert report.server_errors is not None
        assert [(c.project_id, c.count) for c in report.server_errors.counts] == [
            ("solis-dev", 18532),
            ("solis-prd", 3),
        ]
        assert metrics.windows == [(report.scope.since, report.scope.until)]
        assert report.server_errors.source == "fake metrics"

    def test_given_a_workload_filter_when_listing_then_keeps_the_counts_of_matching_services(self) -> None:
        # given
        metrics = FakeRequestMetrics([make_count(service="api"), make_count(service="web")])

        # when
        report = _failures(FailureFilter(workload="AP"), metrics)

        # then
        assert report.server_errors is not None
        assert [c.service for c in report.server_errors.counts] == ["api"]

    @pytest.mark.parametrize(
        "match",
        [
            # --- Case 1: another product ---
            FailureFilter(service=COMPOSER),
            # --- Case 2: another kind of Cloud Run failure ---
            FailureFilter(kind=FailureKind.CONTAINER),
        ],
    )
    def test_given_a_filter_without_requests_when_listing_then_does_not_read_metrics(
        self, match: FailureFilter
    ) -> None:
        # given
        metrics = FakeRequestMetrics([make_count()])

        # when
        report = _failures(match, metrics)

        # then
        assert (report.server_errors, metrics.windows) == (None, [])

    def test_given_a_window_beyond_retention_when_listing_then_counts_from_the_retention(self) -> None:
        # when
        report = _failures(metrics=FakeRequestMetrics(), since=NOW - timedelta(weeks=8))

        # then
        assert report.server_errors is not None
        assert report.server_errors.since == NOW - METRICS_RETENTION
        assert report.scope.since == NOW - timedelta(weeks=8)

    def test_given_metrics_down_when_listing_then_answers_from_the_logs_and_says_so(self) -> None:
        # when
        report = _failures(metrics=FakeRequestMetrics(unavailable=True))

        # then
        assert report.groups
        assert report.server_errors is not None
        assert [item.project_id for item in report.server_errors.unreachable] == ["solis-dev", "solis-prd"]
        assert report.complete is True

    def test_given_cut_logs_when_building_the_payload_then_gives_the_exact_count_beside_the_entries_read(
        self,
    ) -> None:
        # given
        report = _failures(metrics=FakeRequestMetrics([make_count(count=18532)]), limit=2)

        # when
        payload = payloads.failures(report, detail=False)

        # then
        assert report.truncated_projects == ("solis-dev",)
        assert [(g["entries"], g["requests"]) for g in payload["failures"]] == [(2, 18532)]
        assert payload["server_errors"]["requests"] == 18532
        assert payload["server_errors"]["counts"][0] == {
            "project_id": "solis-dev",
            "service": "api",
            "location": "europe-west1",
            "status": 503,
            "requests": 18532,
        }

    def test_given_no_metrics_when_building_the_payload_then_has_no_counts(self) -> None:
        # when
        payload = payloads.failures(_failures(), detail=False)

        # then
        assert payload["server_errors"] is None
        assert "requests" not in payload["failures"][0]


class TestRender:
    def _render(self, report) -> str:
        out = StringIO()
        render.failures_table(report, Console(file=out, width=200, color_system=None))
        return out.getvalue()

    def test_given_cut_logs_when_rendering_then_shows_the_exact_count_and_the_entries_read(self) -> None:
        # when
        text = self._render(_failures(metrics=FakeRequestMetrics([make_count(count=18532)]), limit=2))

        # then
        assert "5xx requests counted by fake metrics" in text
        assert "18,532" in text
        assert "2 (cut)" in text

    def test_given_projects_without_metrics_when_rendering_then_groups_them_per_reason(self) -> None:
        # given
        metrics = FakeRequestMetrics(unreachable=frozenset({"solis-dev", "solis-prd"}))

        # when
        text = self._render(_failures(metrics=metrics))

        # then
        assert "5xx not counted for solis-dev, solis-prd: no monitoring.timeSeries.list" in text
        assert text.count("5xx not counted") == 1


class TestBrief:
    def test_given_teams_when_briefing_then_gives_each_team_the_5xx_of_its_services(self) -> None:
        # given
        ownership = parse_ownership(
            """
            [teams.payments]
            projects = ["billing-prd"]
            workloads = ["shared-prd/Checkout"]
            """
        )
        metrics = FakeRequestMetrics(
            [
                make_count("billing-prd", "invoices", 500, 40),
                make_count("shared-prd", "checkout", 503, 900),
                make_count("shared-prd", "search", 503, 7),
            ]
        )

        # when
        report = service.brief(
            NOW - timedelta(hours=24),
            ownership,
            failure_source=FakeFailureSource(),
            audit=FakeAuditEventSource(),
            clock=_clock,
            directory=FakeProjectDirectory(["billing-prd", "shared-prd"]),
            parent="organizations/1",
            metrics=metrics,
        )

        # then
        sections = {section.name: section for section in report.teams}
        assert [(c.service, c.count) for c in sections["payments"].server_errors] == [
            ("checkout", 900),
            ("invoices", 40),
        ]
        assert sections["payments"].requests_failed == 940
        assert [c.service for c in sections[UNASSIGNED].server_errors] == ["search"]
        assert sections["payments"].quiet is False
        payload = payloads.brief(report)
        assert payload["sources"][-1] == "fake metrics"
        assert payload["teams"][0]["requests_failed"] == 940

    def test_given_single_counts_when_rendering_then_nouns_agree_with_the_count(self) -> None:
        # given: one failure logged, one 5xx counted, no change
        report = service.brief(
            NOW - timedelta(hours=24),
            None,
            failure_source=FakeFailureSource([make_run_failure(5, "billing-prd", workload="invoices")]),
            audit=FakeAuditEventSource(),
            clock=_clock,
            directory=FakeProjectDirectory(["billing-prd"]),
            parent="organizations/1",
            metrics=FakeRequestMetrics([make_count("billing-prd", "invoices", 503, 1)]),
        )

        # when
        out = StringIO()
        render.brief_table(report, Console(file=out, width=200, color_system=None))
        text = out.getvalue()

        # then
        assert "1 failed entry in 1 group · 1 5xx request · 0 changes" in text
        assert "billing-prd/invoices 1 request answered 503" in text
        assert "billing-prd/invoices 1 entry:" in text


class _MonitoringClient:
    def __init__(self, series=None, errors: dict[str, Exception] | None = None) -> None:
        self._series = series or []
        self._errors = errors or {}
        self.requests: list = []

    def list_time_series(self, request):
        self.requests.append(request)
        project = request.name.removeprefix("projects/")
        if project in self._errors:
            raise self._errors[project]
        return self._series


def _series(service: str, code: str, *values: int):
    return SimpleNamespace(
        resource=SimpleNamespace(labels={"service_name": service, "location": "europe-west1"}),
        metric=SimpleNamespace(labels={"response_code": code}),
        points=[SimpleNamespace(value=SimpleNamespace(int64_value=value)) for value in values],
    )


class TestCloudMonitoringAdapter:
    def test_given_series_when_reading_then_sums_each_service_and_status(self) -> None:
        # given
        client = _MonitoringClient([_series("api", "503", 1200, 34), _series("web", "500", 0)])

        # when
        read = CloudMonitoringRequestMetrics(client).server_errors(["solis-dev"], NOW - timedelta(days=1), NOW)

        # then
        assert [(c.service, c.status, c.count) for c in read.counts] == [("api", 503, 1234)]
        request = client.requests[0]
        assert request.name == "projects/solis-dev"
        assert request.aggregation.alignment_period == timedelta(days=1)
        assert 'resource.labels.project_id="solis-dev"' in request.filter

    def test_given_errors_when_reading_then_reports_each_project_with_its_reason(self) -> None:
        # given
        client = _MonitoringClient(
            [_series("api", "503", 5)],
            {"locked": PermissionDenied("denied"), "flaky": ServiceUnavailable("try later")},
        )

        # when
        read = CloudMonitoringRequestMetrics(client).server_errors(
            ["solis-dev", "locked", "flaky"], NOW - timedelta(hours=1), NOW
        )

        # then
        assert [c.project_id for c in read.counts] == ["solis-dev"]
        reasons = {item.project_id: item.reason for item in read.unreachable}
        assert "monitoring.timeSeries.list" in reasons["locked"]
        assert "try later" in reasons["flaky"]

    def test_given_a_project_when_building_the_filter_then_keeps_its_own_5xx_series(self) -> None:
        assert build_server_errors_filter("solis-dev") == (
            'metric.type="run.googleapis.com/request_count" AND metric.labels.response_code_class="5xx" '
            'AND resource.labels.project_id="solis-dev"'
        )
