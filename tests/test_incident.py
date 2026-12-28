from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta
from functools import partial

import anyio
from mcp.client import Client
from typer.testing import CliRunner

from orbee import cli, payloads, service
from orbee.core.failures import FailureGroup
from orbee.core.incident import MAX_READS_BACK, LeadKind, LeadStrength, pick_episode, rank_leads, split_episodes
from orbee.mcp import build_server
from tests.conftest import (
    NOW,
    FakeAuditEventSource,
    FakeFailureSource,
    FakeIamPolicySource,
    FakeProjectDirectory,
    FakeSharedVpcSource,
    make_binding,
    make_event,
    make_run_failure,
)
from tests.test_cli import _fake_services

PROJECT = "solis-dev"
RUN = "projects/solis-dev/locations/europe-west1/services"


def _clock():
    return NOW


def _group(first_minutes_ago: int, last_minutes_ago: int | None = None, workload: str = "checkout") -> FailureGroup:
    last = last_minutes_ago if last_minutes_ago is not None else first_minutes_ago
    failure = make_run_failure(last, workload=workload)
    return FailureGroup(latest=failure, first_seen=NOW - timedelta(minutes=first_minutes_ago), count=3)


def _change(minutes_ago: int, resource: str, method: str = "google.cloud.run.v2.Services.UpdateService"):
    return replace(make_event(minutes_ago), resource_name=resource, method=method)


class TestEpisodes:
    def test_given_the_same_error_hours_apart_when_splitting_then_makes_one_episode_each(self) -> None:
        # given: one group by headline, two incidents in time
        failures = [make_run_failure(minutes, workload="checkout") for minutes in (300, 295, 60, 50, 45)]

        # when
        episodes = split_episodes(failures)

        # then
        assert [(len(episode.groups), episode.groups[0].count) for episode in episodes] == [(1, 2), (1, 3)]
        assert episodes[-1].start == NOW - timedelta(minutes=60)

    def test_given_a_time_when_picking_then_returns_the_episode_containing_it(self) -> None:
        episodes = split_episodes([make_run_failure(minutes) for minutes in (300, 290, 60, 10)])

        assert pick_episode(episodes, NOW - timedelta(minutes=295)) is episodes[0]
        assert pick_episode(episodes, None) is episodes[-1]

    def test_given_a_time_copied_to_the_second_when_picking_then_returns_the_episode_starting_in_that_second(
        self,
    ) -> None:
        # given: the latest episode starts 23 ms into a second, the answer shows it without them
        failures = [make_run_failure(minutes) for minutes in (300, 290)]
        failures.append(
            replace(make_run_failure(60), timestamp=NOW.replace(microsecond=23_400) - timedelta(minutes=60))
        )
        episodes = split_episodes(failures)
        shown = episodes[-1].start.replace(microsecond=0)

        # when
        picked = pick_episode(episodes, shown)

        # then
        assert picked is episodes[-1]


class TestRankLeads:
    def test_given_a_deploy_of_the_failing_workload_just_before_when_ranking_then_it_is_the_strong_lead(self) -> None:
        # given
        changes = [
            _change(35, f"{RUN}/checkout"),
            _change(70, f"{RUN}/checkout"),
            _change(40, "projects/solis-dev/secrets/key/versions/2", "SecretManagerService.AddSecretVersion"),
            _change(36, "projects/solis-dev/buckets/b", "storage.buckets.update"),
            _change(20, f"{RUN}/checkout"),
        ]

        # when
        leads = rank_leads(changes, [_group(30)])

        # then
        first = leads[0]
        assert (first.strength, first.kind, round(first.seconds_before)) == (
            LeadStrength.STRONG,
            LeadKind.WORKLOAD,
            300,
        )
        assert [(lead.strength, lead.kind) for lead in leads[1:]] == [
            (LeadStrength.POSSIBLE, LeadKind.CROSS_CUTTING),
            (LeadStrength.UNLIKELY, LeadKind.OTHER),
            (LeadStrength.EXCLUDED, LeadKind.WORKLOAD),
        ]

    def test_given_changes_to_one_resource_when_ranking_then_merges_them_into_one_lead(self) -> None:
        # given: Cloud Run v1 and v2 name the same service differently
        changes = [
            _change(35, f"{RUN}/checkout"),
            _change(40, "namespaces/solis-dev/services/checkout", "google.cloud.run.v1.Services.ReplaceService"),
            _change(38, "projects/solis-dev/secrets/key/versions/1", "SecretManagerService.DestroySecretVersion"),
            _change(37, "projects/solis-dev/secrets/key/versions/2", "SecretManagerService.AddSecretVersion"),
        ]

        # when
        leads = rank_leads(changes, [_group(30)])

        # then
        assert [(lead.kind, lead.changes) for lead in leads] == [(LeadKind.WORKLOAD, 2), (LeadKind.CROSS_CUTTING, 2)]

    def test_given_another_workload_deployed_just_before_when_ranking_then_it_is_a_possible_dependency(self) -> None:
        leads = rank_leads([_change(35, f"{RUN}/backend"), _change(90, f"{RUN}/other")], [_group(30)])

        assert [(lead.strength, lead.kind) for lead in leads] == [
            (LeadStrength.POSSIBLE, LeadKind.OTHER_WORKLOAD),
            (LeadStrength.UNLIKELY, LeadKind.OTHER_WORKLOAD),
        ]


class TestLeadsOutsideTheProject:
    def test_given_changes_in_another_project_when_ranking_then_only_cross_cutting_ones_are_possible(self) -> None:
        # given: a network change on the Shared VPC host, a service of the same name elsewhere
        network = replace(
            _change(40, "projects/net-host", "v1.compute.projects.enableXpnResource"), container="projects/net-host"
        )
        same_name = replace(_change(35, "projects/other/locations/l/services/checkout"), container="projects/other")

        # when
        leads = rank_leads([network, same_name], [_group(30)], project=PROJECT)

        # then
        assert [(lead.strength, lead.kind) for lead in leads] == [
            (LeadStrength.POSSIBLE, LeadKind.CROSS_CUTTING),
            (LeadStrength.UNLIKELY, LeadKind.OTHER),
        ]
        assert "outside the project" in leads[0].reason

    def test_given_a_perimeter_change_in_the_organization_when_ranking_then_it_is_a_possible_lead(self) -> None:
        # given: a VPC Service Controls perimeter updated at the organization, before the denials
        perimeter = replace(
            _change(
                40,
                "accessPolicies/123/servicePerimeters/data_perimeter",
                "google.identity.accesscontextmanager.v1.AccessContextManager.UpdateServicePerimeter",
            ),
            container="organizations/123456789012",
        )

        # when
        leads = rank_leads([perimeter], [_group(30)], project=PROJECT)

        # then
        assert [(lead.strength, lead.kind) for lead in leads] == [(LeadStrength.POSSIBLE, LeadKind.CROSS_CUTTING)]


class TestInvestigateIncident:
    def test_given_two_episodes_when_investigating_then_ranks_the_changes_before_each_start(self) -> None:
        # given
        failures = FakeFailureSource(
            [make_run_failure(300, workload="checkout"), make_run_failure(30, workload="checkout")]
        )
        audit = FakeAuditEventSource([_change(35, f"{RUN}/checkout"), _change(305, f"{RUN}/checkout")])

        # when
        report = service.investigate_incident(
            PROJECT, NOW - timedelta(hours=8), "checkout", failure_source=failures, audit=audit, clock=_clock
        )

        # then: one read covers both episodes, each gets the deploy just before its own start
        assert (len(report.episodes), report.first_failure) == (2, NOW - timedelta(minutes=30))
        assert [lead.strength for lead in report.leads] == [LeadStrength.STRONG]
        assert [[lead.strength for lead in leads] for leads in report.episode_leads] == [
            [LeadStrength.STRONG],
            [LeadStrength.STRONG],
        ]
        assert sorted(scope.since for scope in audit.read_scopes) == [
            NOW - timedelta(minutes=360),
            NOW - timedelta(minutes=90),
        ]

    def test_given_a_busy_project_when_investigating_then_older_episodes_keep_their_leads(self) -> None:
        # given: many changes between the episodes, more than one read may return
        busy = [
            _change(minutes, "projects/solis-dev/buckets/b", "storage.buckets.update") for minutes in range(40, 280, 5)
        ]
        audit = FakeAuditEventSource([_change(305, f"{RUN}/checkout"), *busy])
        failures = FakeFailureSource(
            [make_run_failure(300, workload="checkout"), make_run_failure(30, workload="checkout")]
        )

        # when
        report = service.investigate_incident(
            PROJECT,
            NOW - timedelta(hours=8),
            "checkout",
            failure_source=failures,
            audit=audit,
            clock=_clock,
            change_limit=5,
        )

        # then
        assert report.episode_leads[0][0].strength is LeadStrength.STRONG

    def test_given_an_outage_longer_than_the_limit_when_investigating_then_reads_back_to_its_start(self) -> None:
        # given: an outage failing every minute from 60 min ago, an older episode 3 h ago, 15 entries per read
        outage = [make_run_failure(minutes, workload="checkout") for minutes in range(0, 61)]
        older = make_run_failure(180, workload="checkout")
        failures = FakeFailureSource([*outage, older])
        audit = FakeAuditEventSource([_change(65, f"{RUN}/checkout")])

        # when
        report = service.investigate_incident(
            PROJECT,
            NOW - timedelta(hours=8),
            "checkout",
            failure_source=failures,
            audit=audit,
            clock=_clock,
            failure_limit=15,
        )

        # then: the start is the first failure of the outage, the deploy 5 min before is the strong lead
        assert report.first_failure == NOW - timedelta(minutes=60)
        assert not report.start_uncertain
        assert report.leads[0].strength is LeadStrength.STRONG
        assert len(failures.calls) == 5

    def test_given_an_outage_longer_than_every_read_when_investigating_then_says_its_start_is_uncertain(
        self,
    ) -> None:
        # given: an outage failing every minute for 3 h, 10 entries per read
        failures = FakeFailureSource([make_run_failure(minutes, workload="checkout") for minutes in range(0, 180)])

        # when
        report = service.investigate_incident(
            PROJECT,
            NOW - timedelta(hours=8),
            "checkout",
            failure_source=failures,
            audit=FakeAuditEventSource(),
            clock=_clock,
            failure_limit=10,
        )

        # then: five reads reach about 45 min back, not the start 3 h ago: flagged on the answer and on
        # the episode, and bounded by the first failure of the window
        assert len(failures.calls) == 1 + MAX_READS_BACK
        assert NOW - timedelta(minutes=50) <= report.first_failure <= NOW - timedelta(minutes=40)
        assert report.start_uncertain
        payload = payloads.incident(report)
        assert payload["episodes"][0]["start_uncertain"] is True
        assert payload["start_between"][0] == (NOW - timedelta(minutes=179)).isoformat()
        assert payload["failing_at_window_start"] is False

    def test_given_an_outage_older_than_the_window_when_investigating_then_says_it_may_predate_it(self) -> None:
        # given: failing every minute for 3 h, read over the last 2 h only
        failures = FakeFailureSource([make_run_failure(minutes, workload="checkout") for minutes in range(0, 180)])

        # when
        report = service.investigate_incident(
            PROJECT,
            NOW - timedelta(hours=2),
            "checkout",
            failure_source=failures,
            audit=FakeAuditEventSource(),
            clock=_clock,
            failure_limit=10,
        )

        # then
        assert report.start_uncertain
        assert report.failing_at_window_start

    def test_given_failures_under_the_limit_when_investigating_then_reads_them_once(self) -> None:
        # given
        failures = FakeFailureSource([make_run_failure(minutes, workload="checkout") for minutes in range(0, 5)])

        # when
        report = service.investigate_incident(
            PROJECT,
            NOW - timedelta(hours=8),
            "checkout",
            failure_source=failures,
            audit=FakeAuditEventSource(),
            clock=_clock,
        )

        # then
        assert len(failures.calls) == 1
        assert not report.start_uncertain

    def test_given_related_projects_and_a_directory_when_investigating_then_reads_their_changes_too(self) -> None:
        # given
        org_change = replace(
            _change(40, "organizations/123456789012", "SetIamPolicy"), container="organizations/123456789012"
        )
        host_change = replace(
            _change(45, "projects/net-host", "v1.compute.firewalls.patch"), container="projects/net-host"
        )
        audit = FakeAuditEventSource([org_change, host_change])

        # when
        report = service.investigate_incident(
            PROJECT,
            NOW - timedelta(hours=2),
            failure_source=FakeFailureSource([make_run_failure(30, workload="checkout")]),
            audit=audit,
            clock=_clock,
            related=["net-host"],
            directory=FakeProjectDirectory(),
        )

        # then
        assert report.changes_read_in == (PROJECT, "net-host", "folders/22", "organizations/123456789012")
        assert {lead.change.container for lead in report.leads} == {"organizations/123456789012", "projects/net-host"}
        assert all(lead.strength is LeadStrength.POSSIBLE for lead in report.leads)

    def test_given_a_shared_vpc_service_project_when_investigating_then_reads_the_host_changes_too(self) -> None:
        # given
        host_change = replace(
            _change(45, "projects/net-host", "v1.compute.firewalls.patch"), container="projects/net-host"
        )
        network = FakeSharedVpcSource(host="net-host")

        # when
        report = service.investigate_incident(
            PROJECT,
            NOW - timedelta(hours=2),
            failure_source=FakeFailureSource([make_run_failure(30, workload="checkout")]),
            audit=FakeAuditEventSource([host_change]),
            clock=_clock,
            network=network,
        )

        # then
        payload = payloads.incident(report)
        assert network.asked == [PROJECT]
        assert report.changes_read_in == (PROJECT, "net-host")
        assert [lead.change.container for lead in report.leads] == ["projects/net-host"]
        assert payload["shared_vpc_host"] == "net-host"
        assert not any("Shared VPC" in gap for gap in payload["not_checked"])

    def test_given_the_host_also_named_as_related_when_investigating_then_reads_it_once(self) -> None:
        report = service.investigate_incident(
            PROJECT,
            NOW - timedelta(hours=2),
            failure_source=FakeFailureSource([make_run_failure(30, workload="checkout")]),
            audit=FakeAuditEventSource(),
            clock=_clock,
            related=["net-host", "secrets"],
            network=FakeSharedVpcSource(host="net-host"),
        )

        assert report.changes_read_in == (PROJECT, "net-host", "secrets")

    def test_given_a_project_without_shared_vpc_when_investigating_then_reads_only_the_project(self) -> None:
        report = service.investigate_incident(
            PROJECT,
            NOW - timedelta(hours=2),
            failure_source=FakeFailureSource([make_run_failure(30, workload="checkout")]),
            audit=FakeAuditEventSource(),
            clock=_clock,
            network=FakeSharedVpcSource(),
        )

        payload = payloads.incident(report)
        assert (report.changes_read_in, payload["shared_vpc_host"]) == ((PROJECT,), None)
        assert not any("Shared VPC" in gap for gap in payload["not_checked"])

    def test_given_an_unreadable_shared_vpc_host_when_investigating_then_says_so_in_what_was_not_checked(
        self,
    ) -> None:
        report = service.investigate_incident(
            PROJECT,
            NOW - timedelta(hours=2),
            failure_source=FakeFailureSource([make_run_failure(30, workload="checkout")]),
            audit=FakeAuditEventSource(),
            clock=_clock,
            network=FakeSharedVpcSource(error="you need compute.projects.get"),
        )

        assert report.changes_read_in == (PROJECT,)
        assert any(
            "Shared VPC host" in gap and "compute.projects.get" in gap
            for gap in payloads.incident(report)["not_checked"]
        )

    def test_given_no_failure_when_investigating_then_does_not_look_up_the_shared_vpc_host(self) -> None:
        network = FakeSharedVpcSource(host="net-host")

        service.investigate_incident(
            PROJECT,
            NOW - timedelta(hours=1),
            failure_source=FakeFailureSource(),
            audit=FakeAuditEventSource(),
            clock=_clock,
            network=network,
        )

        assert network.asked == []

    def test_given_unreadable_folders_when_investigating_then_says_so_in_what_was_not_checked(self) -> None:
        report = service.investigate_incident(
            PROJECT,
            NOW - timedelta(hours=2),
            failure_source=FakeFailureSource([make_run_failure(30, workload="checkout")]),
            audit=FakeAuditEventSource(),
            clock=_clock,
            directory=FakeProjectDirectory(unavailable=True),
        )

        assert report.changes_read_in == (PROJECT,)
        assert any("folders and organization" in gap for gap in payloads.incident(report)["not_checked"])

    def test_given_no_failure_when_investigating_then_reads_no_change(self) -> None:
        audit = FakeAuditEventSource([_change(35, f"{RUN}/checkout")])

        report = service.investigate_incident(
            PROJECT, NOW - timedelta(hours=1), failure_source=FakeFailureSource(), audit=audit, clock=_clock
        )

        assert (report.episode, report.changes, audit.read_scopes) == (None, None, [])

    def test_given_an_iam_source_when_investigating_then_adds_who_can_reach_the_workload(self) -> None:
        # given
        public = replace(make_binding("allUsers", "roles/run.invoker"), resource=f"//run.googleapis.com/{RUN}/checkout")
        iam = FakeIamPolicySource([public, make_binding("user:a@example.com")])

        # when
        report = service.investigate_incident(
            PROJECT,
            NOW - timedelta(hours=1),
            failure_source=FakeFailureSource([make_run_failure(30, workload="checkout")]),
            audit=FakeAuditEventSource(),
            clock=_clock,
            iam=iam,
            parent="organizations/123456789012",
        )

        # then
        assert [(grant.binding.member, grant.risks) for grant in report.access] == [("allUsers", ("public",))]


class TestIncidentPayload:
    def test_given_an_incident_when_building_then_states_the_rule_the_leads_and_what_was_not_checked(self) -> None:
        # given
        report = service.investigate_incident(
            PROJECT,
            NOW - timedelta(hours=2),
            failure_source=FakeFailureSource([make_run_failure(30, workload="checkout")]),
            audit=FakeAuditEventSource([_change(35, f"{RUN}/checkout")]),
            clock=_clock,
        )

        # when
        payload = payloads.incident(report)

        # then
        [lead] = payload["leads"]
        assert (lead["strength"], lead["kind"], lead["seconds_before_first_failure"]) == ("strong", "workload", 300)
        assert "hypotheses" in payload["lead_rule"]
        assert payload["not_checked"] and payload["start_uncertain"] is False
        assert [event["type"] for event in payload["timeline"]] == ["change", "failure_start"]


class TestIncidentEntrypoints:
    def test_given_an_incident_when_running_the_command_then_prints_the_strong_lead(self, monkeypatch) -> None:
        # given
        from datetime import UTC, datetime

        now = datetime.now(UTC)
        failures = FakeFailureSource([make_run_failure(30, workload="checkout", now=now)])
        audit = FakeAuditEventSource([replace(_change(35, f"{RUN}/checkout"), timestamp=now - timedelta(minutes=35))])
        monkeypatch.setattr(cli, "services", partial(_fake_services, audit, failures))

        # when
        result = CliRunner().invoke(cli.app, ["incident", "-p", PROJECT, "-o", "json"])

        # then
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["leads"][0]["strength"] == "strong"

    def test_given_an_incident_when_calling_the_tool_then_returns_the_leads(self) -> None:
        # given
        failures = FakeFailureSource([make_run_failure(30, workload="checkout", now=NOW)])
        audit = FakeAuditEventSource([_change(35, f"{RUN}/checkout")])
        server = build_server(lambda **kwargs: _fake_services(audit, failures, **kwargs), lambda: NOW)

        async def call():
            async with Client(server) as client:
                return await client.call_tool("investigate_incident", {"project": PROJECT, "since": "2h"})

        # when
        result = anyio.run(call)

        # then
        assert result.is_error is False, result.content
        assert result.structured_content["leads"][0]["kind"] == "workload"
