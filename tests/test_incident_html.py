from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from functools import partial

from typer.testing import CliRunner

from orbee import cli, render, service
from orbee.core.requests import MetricPoint
from tests.conftest import (
    NOW,
    FakeAuditEventSource,
    FakeFailureSource,
    FakeRequestMetrics,
    make_event,
    make_failure,
    make_run_failure,
)
from tests.test_cli import _fake_services

PROJECT = "solis-dev"
RUN = "projects/solis-dev/locations/europe-west1/services"


def _clock():
    return NOW


def _at(minutes_ago: int) -> datetime:
    return NOW - timedelta(minutes=minutes_ago)


def _change(minutes_ago: int, workload: str, actor: str = "alice@example.com"):
    return replace(make_event(minutes_ago), resource_name=f"{RUN}/{workload}", actor=actor)


def _points() -> list[MetricPoint]:
    quiet = [MetricPoint(_at(minutes), 100, 0, 80.0, 2) for minutes in range(80, 30, -1)]
    failing = [MetricPoint(_at(minutes), 100, 20, 3000.0, 9) for minutes in range(30, 0, -1)]
    return quiet + failing


def _page(failures=None, changes=None, metrics=None, **kwargs) -> str:
    report = service.investigate_incident(
        PROJECT,
        NOW - timedelta(hours=8),
        failure_source=FakeFailureSource(failures or [make_run_failure(m, workload="checkout") for m in (30, 20)]),
        audit=FakeAuditEventSource(
            changes if changes is not None else [_change(31, "checkout"), _change(25, "search")]
        ),
        clock=_clock,
        metrics=metrics,
        **kwargs,
    )
    return render.incident_html(report, "9.9.9")


class TestIncidentPage:
    def test_given_metrics_and_leads_when_rendering_then_draws_the_timeline_with_the_leads_as_markers(self) -> None:
        # when
        page = _page(metrics=FakeRequestMetrics(points={"checkout": _points()}))

        # then: 5xx bars, the strong lead labelled on the chart, before/after, the evidence link
        assert page.startswith("<!doctype html>") and "<script" not in page
        assert '<svg class="chart"' in page and '<rect class="err"' in page
        assert '<text class="mark strong"' in page and "UpdateService checkout" in page
        assert "<th>after the start</th><td>96.7</td><td>580</td><td>3,000 ms</td><td>9</td>" in page
        assert 'class="badge strong">strong</span>' in page and ">audit entry</a>" in page
        assert "Hypotheses to check, never causes." in page and "Orbee 9.9.9, read-only" in page

    def test_given_no_metrics_source_when_rendering_then_says_so_and_still_draws_failures_and_changes(self) -> None:
        # when
        page = _page()

        # then
        assert "Metrics not read." in page
        assert '<rect class="band"' in page and '<line class="mark strong"' in page
        assert '<rect class="err"' not in page

    def test_given_unreadable_metrics_when_rendering_then_says_why_instead_of_nothing_to_show(self) -> None:
        # when
        page = _page(metrics=FakeRequestMetrics(unreachable=frozenset({PROJECT})))

        # then
        assert "Metrics could not be read:" in page
        assert "checkout: cannot read the metrics of solis-dev" in page
        assert "No Cloud Run service metrics" not in page

    def test_given_text_from_the_platform_when_rendering_then_escapes_it(self) -> None:
        # given: an actor and an error line carrying markup
        failures = [make_run_failure(30, workload="checkout", message="HTTP 503 <script>alert(1)</script>")]
        changes = [_change(31, "checkout", actor='<img src=x onerror="alert(1)">')]

        # when
        page = _page(failures, changes)

        # then
        assert "<script>alert" not in page and "<img src=x" not in page
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page

    def test_given_cut_failures_when_rendering_then_marks_the_page_partial_with_the_reason(self) -> None:
        # given: the failures are cut, the start may be earlier
        failures = [make_run_failure(minutes, workload="checkout") for minutes in range(300, 0, -1)]

        # when
        page = _page(failures, [], failure_limit=10)

        # then
        assert 'class="badge partial">partial</span>' in page
        assert "the start may be earlier: between" in page

    def test_given_no_failure_when_rendering_then_has_no_chart(self) -> None:
        # when
        page = _page([make_failure(30, project="other")], [])

        # then
        assert "No failure in the window." in page and "<svg" not in page


class TestIncidentCommand:
    def test_given_html_output_when_running_the_command_then_prints_the_page(self, monkeypatch) -> None:
        # given
        failures = FakeFailureSource([make_run_failure(30, workload="checkout", now=NOW)])
        audit = FakeAuditEventSource([_change(35, "checkout")])
        monkeypatch.setattr(cli, "services", partial(_fake_services, audit, failures))

        # when
        result = CliRunner().invoke(cli.app, ["incident", "-p", PROJECT, "--since", "90d", "-o", "html"])

        # then
        assert result.exit_code == 0, result.output
        assert result.output.startswith("<!doctype html>") and "UpdateService checkout" in result.output
