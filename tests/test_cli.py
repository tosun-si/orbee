from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from functools import partial
from types import SimpleNamespace

import click
import pytest
import typer
from typer.testing import CliRunner

from orbee import cli, service
from orbee.core.changes import AuditSource
from orbee.core.errors import SourceUnavailableError
from orbee.core.permissions import READER_PERMISSIONS
from orbee.wiring import Services, load_ownership, utc_now
from tests.conftest import (
    FakeAccessAnalyzer,
    FakeAuditEventSource,
    FakeBigQueryJobsSource,
    FakeDatasetLocations,
    FakeFailureSource,
    FakeIamPolicySource,
    FakePermissionChecker,
    FakeProjectDirectory,
    FakeRecommendationSource,
    FakeResourceInventory,
    make_event,
    make_failure,
    make_run_failure,
)

PARENT = "organizations/123456789012"


def _fake_services(
    source: FakeAuditEventSource | None = None,
    failure_source: FakeFailureSource | None = None,
    directory: FakeProjectDirectory | None = None,
    checker: FakePermissionChecker | None = None,
    audit_source: AuditSource | None = None,
    iam: FakeIamPolicySource | None = None,
    analyzer: FakeAccessAnalyzer | None = None,
    bigquery_jobs: FakeBigQueryJobsSource | None = None,
    inventory: FakeResourceInventory | None = None,
    recommendations: FakeRecommendationSource | None = None,
) -> Services:
    audit, failures = source or FakeAuditEventSource(), failure_source or FakeFailureSource()
    parent = PARENT if directory else None
    return Services(
        list_changes=lambda since, projects, limit, match, until=None: service.list_changes(
            since, projects, limit, source=audit, clock=utc_now, logs=failures, match=match, until=until
        ),
        list_failures=lambda since, projects, limit, match: service.list_failures(
            since, projects, limit, source=failures, clock=utc_now, directory=directory, parent=parent, match=match
        ),
        coverage=lambda since: service.coverage(
            PARENT, since, directory=directory or FakeProjectDirectory(), audit=audit, logs=failures, clock=utc_now
        ),
        doctor=lambda projects: service.doctor(
            parent=None if projects else PARENT,
            projects=projects,
            host_project="platform",
            audit_table="platform.orbee_audit.cloudaudit_googleapis_com_activity",
            checker=checker or FakePermissionChecker(),
            clock=utc_now,
        ),
        list_access=lambda match, limit, risky_only: service.list_access(
            PARENT, match, limit, risky_only, source=iam or FakeIamPolicySource(), clock=utc_now
        ),
        check_access=lambda principal, resource, permissions=(): service.check_access(
            PARENT, principal, resource, permissions, analyzer=analyzer or FakeAccessAnalyzer(), clock=utc_now
        ),
        investigate_incident=lambda project, since, workload=None, lookback=timedelta(hours=1), at=None, related=(): (
            service.investigate_incident(
                project,
                since,
                workload,
                lookback,
                at,
                related=related,
                directory=directory,
                failure_source=failures,
                audit=audit,
                clock=utc_now,
                iam=iam,
                parent=PARENT if iam else None,
            )
        ),
        bigquery_costs=lambda since, top=10, regions=(): service.bigquery_costs(
            PARENT,
            since,
            top,
            regions,
            jobs=bigquery_jobs or FakeBigQueryJobsSource(),
            locations=FakeDatasetLocations(["EU"]),
            clock=utc_now,
        ),
        brief=lambda since, team=None, owners=None: service.brief(
            since,
            load_ownership(owners),
            team,
            failure_source=failures,
            audit=audit,
            clock=utc_now,
            directory=directory,
            parent=parent,
            logs=failures,
        ),
        waste=lambda max_calls=90, unattended=True: service.waste(
            PARENT,
            max_calls,
            unattended,
            inventory=inventory or FakeResourceInventory(),
            source=recommendations or FakeRecommendationSource(),
            clock=utc_now,
        ),
    )


class TestParseWindow:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [("30m", timedelta(minutes=30)), ("24h", timedelta(hours=24)), ("7d", timedelta(days=7))],
    )
    def test_given_duration_when_parsing_then_returns_timedelta(self, value: str, expected: timedelta) -> None:
        assert cli.parse_window(value) == expected

    @pytest.mark.parametrize("value", ["0h", "24", "1w", "-1d", ""])
    def test_given_invalid_duration_when_parsing_then_rejects_it(self, value: str) -> None:
        with pytest.raises(typer.BadParameter):
            cli.parse_window(value)


class TestChangesCommand:
    def test_given_changes_when_running_with_json_output_then_prints_them_with_evidence(self, monkeypatch) -> None:
        # given
        source = FakeAuditEventSource([make_event(5, now=datetime.now(UTC))])
        monkeypatch.setattr(cli, "services", partial(_fake_services, source))

        # when
        result = CliRunner().invoke(cli.app, ["changes", "--since", "1h", "-o", "json"])

        # then
        assert result.exit_code == 0, result.output
        [change] = json.loads(result.output)["changes"]
        assert change["method"] == "google.cloud.run.v2.Services.UpdateService"
        assert change["evidence_url"].startswith("https://console.cloud.google.com/logs/query")

    def test_given_changes_when_running_with_table_output_then_states_source_and_scope(self, monkeypatch) -> None:
        # given
        source = FakeAuditEventSource([make_event(5, now=datetime.now(UTC))])
        monkeypatch.setattr(cli, "services", partial(_fake_services, source))

        # when
        result = CliRunner().invoke(cli.app, ["changes", "-p", "solis-dev"])

        # then
        assert result.exit_code == 0, result.output
        assert "fake audit source" in result.output
        assert "solis-dev" in result.output

    @pytest.mark.parametrize(("arguments", "expected"), [([], None), (["--source", "bigquery"], AuditSource.BIGQUERY)])
    def test_given_a_source_option_when_running_then_reads_the_audit_logs_there(
        self, monkeypatch, arguments, expected
    ) -> None:
        # given
        requested = []

        def services(audit_source=None):
            requested.append(audit_source)
            return _fake_services()

        monkeypatch.setattr(cli, "services", services)

        # when
        result = CliRunner().invoke(cli.app, ["changes", *arguments])

        # then
        assert result.exit_code == 0, result.output
        assert requested == [expected]

    def test_given_filters_when_running_then_shows_only_matching_changes_and_the_filter(self, monkeypatch) -> None:
        # given
        now = datetime.now(UTC)
        source = FakeAuditEventSource([make_event(5, now=now), make_event(6, "solis-prd", now=now)])
        monkeypatch.setattr(cli, "services", partial(_fake_services, source))

        # when
        result = CliRunner().invoke(cli.app, ["changes", "--resource", "solis-prd", "--actor", "ALICE", "-o", "json"])

        # then
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert [change["project_id"] for change in payload["changes"]] == ["solis-prd"]
        assert payload["filter"] == {"method": None, "resource": "solis-prd", "actor": "ALICE"}

    def test_given_an_unreadable_project_when_running_then_reports_it_and_exits_3(self, monkeypatch) -> None:
        # given
        failure_source = FakeFailureSource(unreachable=frozenset({"solis-prd"}))
        monkeypatch.setattr(cli, "services", partial(_fake_services, failure_source=failure_source))

        # when
        result = CliRunner().invoke(cli.app, ["changes", "-p", "solis-dev", "-p", "solis-prd"], env={"COLUMNS": "200"})

        # then
        assert result.exit_code == cli.PARTIAL_EXIT_CODE, result.output
        assert "Unreachable solis-prd" in result.output
        assert "changes unknown, not absent" in result.output

    def test_given_unavailable_source_when_running_then_exits_with_error(self, monkeypatch) -> None:
        # given
        monkeypatch.setattr(cli, "services", partial(_fake_services, FakeAuditEventSource(unavailable=True)))

        # when
        result = CliRunner().invoke(cli.app, ["changes"])

        # then
        assert result.exit_code == 1
        assert "fake source is down" in result.output

    def test_given_missing_settings_when_running_then_names_the_variable(self, monkeypatch) -> None:
        # given
        monkeypatch.delenv("ORBEE_PROJECT", raising=False)

        # when
        result = CliRunner().invoke(cli.app, ["changes"])

        # then
        assert result.exit_code == 1
        assert "ORBEE_PROJECT" in result.output


class TestFailuresCommand:
    def test_given_task_failure_when_running_with_json_output_then_prints_it_with_evidence(self, monkeypatch) -> None:
        # given
        failure_source = FakeFailureSource([make_failure(5, now=datetime.now(UTC))])
        monkeypatch.setattr(cli, "services", partial(_fake_services, failure_source=failure_source))

        # when
        result = CliRunner().invoke(cli.app, ["failures", "-p", "solis-dev", "--since", "1h", "-o", "json"])

        # then
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        [failure] = payload["failures"]
        assert (failure["kind"], failure["dag_id"], failure["task_id"]) == ("task", "sales_daily", "load_orders")
        assert failure["evidence_url"].startswith("https://console.cloud.google.com/logs/query")
        assert payload["complete"] is True

    def test_given_task_failure_when_running_with_table_output_then_states_source_and_task(self, monkeypatch) -> None:
        # given
        failure_source = FakeFailureSource([make_failure(5, now=datetime.now(UTC))])
        monkeypatch.setattr(cli, "services", partial(_fake_services, failure_source=failure_source))

        # when
        result = CliRunner().invoke(cli.app, ["failures", "-p", "solis-dev"], env={"COLUMNS": "200"})

        # then
        assert result.exit_code == 0, result.output
        assert "fake failure source" in result.output
        assert "load_orders" in result.output

    def test_given_one_unreachable_project_when_running_then_exits_with_partial_code(self, monkeypatch) -> None:
        # given
        failure_source = FakeFailureSource(unreachable=frozenset({"solis-prd"}))
        monkeypatch.setattr(cli, "services", partial(_fake_services, failure_source=failure_source))

        # when
        result = CliRunner().invoke(cli.app, ["failures", "-p", "solis-dev", "-p", "solis-prd"])

        # then
        assert result.exit_code == cli.PARTIAL_EXIT_CODE
        assert "Unreachable" in result.output
        assert "solis-prd" in result.output

    def test_given_every_project_unreachable_when_running_then_exits_with_error(self, monkeypatch) -> None:
        # given
        failure_source = FakeFailureSource(unreachable=frozenset({"solis-dev"}))
        monkeypatch.setattr(cli, "services", partial(_fake_services, failure_source=failure_source))

        # when
        result = CliRunner().invoke(cli.app, ["failures", "-p", "solis-dev"])

        # then
        assert result.exit_code == 1
        assert "no access to the logs of solis-dev" in result.output

    def test_given_no_project_and_no_parent_when_running_then_asks_for_one(self, monkeypatch) -> None:
        # given
        monkeypatch.setattr(cli, "services", _fake_services)

        # when
        result = CliRunner().invoke(cli.app, ["failures"])

        # then
        assert result.exit_code == 1
        assert "ORBEE_PARENT" in click.unstyle(result.output)

    def test_given_no_project_and_a_parent_when_running_then_reads_every_listed_project(self, monkeypatch) -> None:
        # given
        failure_source = FakeFailureSource([make_run_failure(5, "gb-api-prd", now=datetime.now(UTC))])
        directory = FakeProjectDirectory(["gb-api-dev", "gb-api-prd"])
        monkeypatch.setattr(
            cli, "services", partial(_fake_services, failure_source=failure_source, directory=directory)
        )

        # when
        result = CliRunner().invoke(cli.app, ["failures", "-o", "json"])

        # then
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert (payload["discovered_under"], payload["projects"]) == (PARENT, ["gb-api-dev", "gb-api-prd"])
        assert [failure["subject"] for failure in payload["failures"]] == ["HTTP 503"]


class TestCoverageCommand:
    def test_given_project_with_unreadable_logs_when_running_then_shows_the_blind_spot_and_exits_3(
        self, monkeypatch
    ) -> None:
        # given
        directory = FakeProjectDirectory(["gb-api-dev", "gb-api-prd"])
        failure_source = FakeFailureSource(unreachable=frozenset({"gb-api-prd"}))
        monkeypatch.setattr(
            cli, "services", partial(_fake_services, failure_source=failure_source, directory=directory)
        )

        # when
        result = CliRunner().invoke(cli.app, ["coverage"], env={"COLUMNS": "200"})

        # then
        assert result.exit_code == cli.PARTIAL_EXIT_CODE
        assert "no access to the logs of gb-api-prd" in result.output

    def test_given_full_coverage_when_running_with_json_then_exits_0(self, monkeypatch) -> None:
        # given
        directory = FakeProjectDirectory(["gb-api-dev"])
        monkeypatch.setattr(cli, "services", partial(_fake_services, directory=directory))

        # when
        result = CliRunner().invoke(cli.app, ["coverage", "-o", "json"])

        # then
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert (payload["parent"], payload["blind_spots"]) == (PARENT, 0)
        assert payload["projects"][0]["logs_readable"] is True

    def test_given_unreadable_audit_logs_when_running_then_shows_unknown_and_exits_3(self, monkeypatch) -> None:
        # given
        source = FakeAuditEventSource(unavailable=True)
        directory = FakeProjectDirectory(["gb-api-dev"])
        monkeypatch.setattr(cli, "services", partial(_fake_services, source=source, directory=directory))

        # when
        result = CliRunner().invoke(cli.app, ["coverage"], env={"COLUMNS": "200"})

        # then
        assert result.exit_code == cli.PARTIAL_EXIT_CODE
        assert "Audit logs unreadable" in result.output
        assert "unknown" in result.output


class TestDoctorCommand:
    def test_given_missing_permissions_when_running_then_prints_the_grant_commands_and_exits_3(
        self, monkeypatch
    ) -> None:
        # given
        monkeypatch.setattr(cli, "services", _fake_services)

        # when
        result = CliRunner().invoke(
            cli.app, ["doctor", "--member", "group:platform@example.com"], env={"COLUMNS": "250"}
        )

        # then
        output = click.unstyle(result.output)
        assert result.exit_code == cli.PARTIAL_EXIT_CODE
        assert "gcloud iam roles create orbeeReader --organization=123456789012" in output
        assert "--member=group:platform@example.com --role=roles/bigquery.jobUser" in output

    def test_given_every_permission_held_when_running_with_json_then_exits_0(self, monkeypatch) -> None:
        # given
        held = {
            PARENT: list(READER_PERMISSIONS),
            "projects/platform": ["bigquery.jobs.create"],
            "platform.orbee_audit.cloudaudit_googleapis_com_activity": [
                "bigquery.tables.get",
                "bigquery.tables.getData",
            ],
        }
        monkeypatch.setattr(cli, "services", partial(_fake_services, checker=FakePermissionChecker(held=held)))

        # when
        result = CliRunner().invoke(cli.app, ["doctor", "-o", "json"])

        # then
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["ok"] is True
        assert all(check["fix"] == [] for check in payload["checks"])


class TestLazyWiring:
    def test_given_cli_imported_when_no_command_ran_then_no_cloud_or_mcp_sdk_is_loaded(self) -> None:
        # given
        script = (
            "import sys, orbee.cli; "
            "print(sorted(m for m in sys.modules if m.startswith(('google.cloud', 'mcp.')) or m == 'mcp'))"
        )

        # when
        result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)

        # then
        assert result.stdout.strip() == "[]"


class TestRendering:
    def test_given_log_message_with_brackets_when_rendering_table_then_prints_it_verbatim(self, monkeypatch) -> None:
        # given
        message = "Broken DAG: [/home/airflow/gcs/dags/sales.py] SyntaxError"
        failure = make_failure(5, task=None, source_log="airflow-scheduler", message=message, now=datetime.now(UTC))
        monkeypatch.setattr(cli, "services", partial(_fake_services, failure_source=FakeFailureSource([failure])))

        # when
        result = CliRunner().invoke(cli.app, ["failures", "-p", "solis-dev"], env={"COLUMNS": "200"})

        # then
        assert result.exit_code == 0, result.output
        assert message in result.output


class TestIncidentAt:
    @pytest.mark.parametrize(
        "value",
        [
            "2026-12-20T10:29:37",
            "2026-12-20 10:29:37",
            "2026-12-20T10:29:37Z",
            "2026-12-20T10:29:37+00:00",
            "2026-12-20T11:29:37+01:00",
            "2026-12-20T10:29:37.023400+00:00",
        ],
    )
    def test_given_a_time_as_orbee_prints_it_when_investigating_then_passes_it_in_utc(
        self, monkeypatch: pytest.MonkeyPatch, value: str
    ) -> None:
        # given
        seen: list[datetime] = []

        def investigate(project, since, workload, lookback, at, related):
            seen.append(at)
            raise SourceUnavailableError("stop here")

        monkeypatch.setattr(cli, "services", lambda **_: SimpleNamespace(investigate_incident=investigate))

        # when
        CliRunner().invoke(cli.app, ["incident", "-p", "solis-dev", "--at", value])

        # then
        (at,) = seen
        assert at.replace(microsecond=0) == datetime(2026, 12, 20, 10, 29, 37, tzinfo=UTC)
