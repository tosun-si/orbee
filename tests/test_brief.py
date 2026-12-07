from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import anyio
import pytest
from mcp.client import Client
from typer.testing import CliRunner

from orbee import cli, payloads, service
from orbee.core.brief import UNASSIGNED, group_sensitive, is_sensitive, parse_ownership
from orbee.core.errors import ConfigurationError, InvalidScopeError
from orbee.mcp import build_server
from tests.conftest import (
    NOW,
    FakeAuditEventSource,
    FakeFailureSource,
    FakeProjectDirectory,
    make_event,
    make_run_failure,
)
from tests.test_cli import _fake_services

OWNERS = """
[teams.payments]
projects = ["billing-prd"]
workloads = ["shared-prd/checkout"]

[teams.data]
projects = ["lake-prd"]
"""
RUN = "locations/europe-west1/services"


def _clock():
    return NOW


def _change(
    minutes_ago: int,
    project: str,
    resource: str,
    method: str = "google.cloud.run.v2.Services.UpdateService",
    now: datetime = NOW,
):
    return replace(make_event(minutes_ago, project, now), resource_name=resource, method=method)


def _sources(now: datetime = NOW):
    failures = FakeFailureSource(
        [
            make_run_failure(10, "billing-prd", workload="invoices", now=now),
            make_run_failure(20, "shared-prd", workload="checkout", now=now),
            make_run_failure(30, "shared-prd", workload="search", now=now),
        ]
    )
    audit = FakeAuditEventSource(
        [
            _change(15, "billing-prd", f"projects/billing-prd/{RUN}/invoices", now=now),
            _change(25, "shared-prd", f"projects/shared-prd/{RUN}/checkout", now=now),
            _change(35, "lake-prd", "projects/lake-prd", "SetIamPolicy", now=now),
            _change(45, "shared-prd", f"projects/shared-prd/{RUN}/search", now=now),
        ]
    )
    directory = FakeProjectDirectory(["billing-prd", "shared-prd", "lake-prd", "idle-prd"])
    return failures, audit, directory


def _brief(ownership=None, team=None):
    failures, audit, directory = _sources()
    return service.brief(
        NOW - timedelta(hours=24),
        ownership,
        team,
        failure_source=failures,
        audit=audit,
        clock=_clock,
        directory=directory,
        parent="organizations/123456789012",
        logs=failures,
    )


class TestOwnership:
    def test_given_teams_with_projects_and_workloads_when_parsing_then_reads_both(self) -> None:
        # when
        ownership = parse_ownership(OWNERS)

        # then
        payments = ownership.team("payments")
        assert payments.projects == {"billing-prd"}
        assert payments.workloads == {("shared-prd", "checkout")}
        assert payments.read_projects == {"billing-prd", "shared-prd"}

    @pytest.mark.parametrize(
        "text",
        ["teams = 1", "[teams.a]\nprojects = []", "[teams.a]\nworkloads = ['no-slash']", "not toml ["],
    )
    def test_given_an_invalid_file_when_parsing_then_says_what_is_wrong(self, text: str) -> None:
        # when / then
        with pytest.raises(ConfigurationError):
            parse_ownership(text)

    def test_given_an_unknown_team_when_asking_then_lists_the_known_ones(self) -> None:
        # when / then
        with pytest.raises(InvalidScopeError, match="payments, data"):
            parse_ownership(OWNERS).team("search")


class TestSensitive:
    @pytest.mark.parametrize(
        ("method", "sensitive"),
        [
            ("SetIamPolicy", True),
            ("google.iam.admin.v1.CreateServiceAccountKey", True),
            ("google.iam.admin.v1.UpdateRole", True),
            ("google.cloud.orgpolicy.v2.OrgPolicy.UpdatePolicy", True),
            ("v1.compute.firewalls.insert", True),
            ("google.identity.accesscontextmanager.v1.AccessContextManager.UpdateServicePerimeter", True),
            ("google.cloud.run.v2.Services.UpdateService", False),
            ("storage.buckets.update", False),
        ],
    )
    def test_given_a_method_when_classifying_then_flags_access_and_perimeter_changes(
        self, method: str, sensitive: bool
    ) -> None:
        # when / then
        assert is_sensitive(_change(1, "p", "projects/p", method)) is sensitive


class TestSensitiveGroups:
    def test_given_repeated_policy_writes_when_grouping_then_one_group_per_actor_and_resource_people_first(
        self,
    ) -> None:
        # given: a CI account rewrites a policy 3 times under two method names, a person once
        ci = "ci@p.iam.gserviceaccount.com"
        changes = [
            replace(_change(1, "p", "projects/p", "SetIamPolicy"), actor=ci),
            replace(_change(2, "p", "projects/p", "google.cloud.resourcemanager.v3.Projects.SetIamPolicy"), actor=ci),
            replace(_change(3, "p", "projects/p", "SetIamPolicy"), actor=ci),
            _change(30, "p", "projects/p", "SetIamPolicy"),
        ]

        # when
        groups = group_sensitive(changes)

        # then
        assert [(group.by_person, group.count) for group in groups] == [(True, 1), (False, 3)]


class TestBrief:
    def test_given_no_ownership_when_briefing_then_one_section_for_the_organization(self) -> None:
        # when
        report = _brief()

        # then
        (section,) = report.teams
        assert section.name == "organization"
        assert len(section.failures) == 3 and len(section.changes) == 4
        assert [change.method for change in section.sensitive] == ["SetIamPolicy"]

    def test_given_teams_when_briefing_then_splits_per_team_and_keeps_the_rest_unassigned(self) -> None:
        # when
        report = _brief(parse_ownership(OWNERS))

        # then
        sections = {section.name: section for section in report.teams}
        assert {g.latest.workload for g in sections["payments"].failures} == {"invoices", "checkout"}
        assert len(sections["payments"].changes) == 2
        assert [c.method for c in sections["data"].sensitive] == ["SetIamPolicy"]
        assert {g.latest.workload for g in sections[UNASSIGNED].failures} == {"search"}
        assert sections[UNASSIGNED].projects == ("idle-prd",)

    def test_given_a_team_when_briefing_then_reads_only_its_projects(self) -> None:
        # given
        failures, audit, directory = _sources()

        # when
        report = service.brief(
            NOW - timedelta(hours=24),
            parse_ownership(OWNERS),
            "payments",
            failure_source=failures,
            audit=audit,
            clock=_clock,
            directory=directory,
            parent="organizations/123456789012",
            logs=failures,
        )

        # then
        assert failures.calls == [["billing-prd", "shared-prd"]]
        assert [section.name for section in report.teams] == ["payments"]

    def test_given_a_team_without_ownership_when_briefing_then_fails(self) -> None:
        # when / then
        with pytest.raises(InvalidScopeError, match="ownership file"):
            _brief(team="payments")

    def test_given_a_brief_when_building_the_payload_then_counts_quiet_teams_and_lists_sensitive_changes(
        self,
    ) -> None:
        # given
        ownership = parse_ownership(OWNERS + '\n[teams.web]\nprojects = ["idle-prd"]\n')

        # when
        payload = payloads.brief(_brief(ownership))

        # then
        assert payload["quiet_teams"] == ["web"]
        data = next(team for team in payload["teams"] if team["team"] == "data")
        assert data["sensitive_changes"] == 1 and data["sensitive"][0]["evidence_url"]
        assert data["sensitive"][0]["by_person"] is True
        assert payload["complete"] is True and payload["collected_at"]


class TestBriefEntrypoints:
    def test_given_an_owners_file_when_running_the_command_then_prints_each_team(self, monkeypatch, tmp_path) -> None:
        # given
        owners = tmp_path / "owners.toml"
        owners.write_text(OWNERS)
        failures, audit, directory = _sources(datetime.now(UTC))
        monkeypatch.setattr(cli, "services", lambda audit_source=None: _fake_services(audit, failures, directory))

        # when
        result = CliRunner().invoke(cli.app, ["brief", "--owners", str(owners), "-o", "json"])

        # then
        assert result.exit_code == 0, result.output
        assert [team["team"] for team in json.loads(result.output)["teams"]] == ["payments", "data", UNASSIGNED]

    def test_given_a_missing_owners_file_when_running_the_command_then_fails_with_the_path(self, monkeypatch) -> None:
        # given
        failures, audit, directory = _sources()
        monkeypatch.setattr(cli, "services", lambda audit_source=None: _fake_services(audit, failures, directory))

        # when
        result = CliRunner().invoke(cli.app, ["brief", "--owners", "/nope/owners.toml"])

        # then
        assert result.exit_code == 1
        assert "/nope/owners.toml" in result.output

    def test_given_the_server_when_calling_the_tool_then_returns_the_brief(self) -> None:
        # given
        failures, audit, directory = _sources()
        server = build_server(lambda audit_source=None: _fake_services(audit, failures, directory), _clock)

        async def call():
            async with Client(server) as client:
                return await client.call_tool("morning_brief", {"since": "24h"})

        # when
        result = anyio.run(call)

        # then
        assert not result.is_error
        assert result.structured_content["teams"][0]["team"] == "organization"
