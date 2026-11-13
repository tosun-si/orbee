from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from functools import partial

import click
import pytest
import typer
from typer.testing import CliRunner

from orbee import cli, service
from orbee.wiring import Services, utc_now
from tests.conftest import FakeAuditEventSource, FakeFailureSource, make_event, make_failure


def _fake_services(
    source: FakeAuditEventSource | None = None, failure_source: FakeFailureSource | None = None
) -> Services:
    audit, failures = source or FakeAuditEventSource(), failure_source or FakeFailureSource()
    return Services(
        list_changes=lambda since, projects, limit: service.list_changes(
            since, projects, limit, source=audit, clock=utc_now
        ),
        list_failures=lambda since, projects, limit: service.list_failures(
            since, projects, limit, source=failures, clock=utc_now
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

    def test_given_no_project_when_running_then_rejects_the_command(self) -> None:
        # when
        result = CliRunner().invoke(cli.app, ["failures"])

        # then
        assert result.exit_code == 2
        assert "--project" in click.unstyle(result.output)  # CI forces colors: codes split the option name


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
