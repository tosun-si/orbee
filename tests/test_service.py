from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from orbee import service
from orbee.core.changes import ChangeFilter
from orbee.core.errors import InvalidScopeError, SourceUnavailableError
from orbee.core.failures import VPC_SC, FailureFilter, FailureKind
from orbee.core.permissions import READER_PERMISSIONS
from tests.conftest import (
    NOW,
    FakeAuditEventSource,
    FakeFailureSource,
    FakePermissionChecker,
    FakeProjectDirectory,
    make_event,
    make_failure,
    make_run_failure,
)

PARENT = "organizations/123456789012"


def _clock():
    return NOW


class TestListChanges:
    def test_given_changes_when_listing_then_returns_most_recent_first(self) -> None:
        # given
        source = FakeAuditEventSource([make_event(90), make_event(5), make_event(30)])

        # when
        report = service.list_changes(NOW - timedelta(hours=2), source=source, clock=_clock)

        # then
        assert [change.log_entry_id for change in report.changes] == [
            "entry-solis-dev-5",
            "entry-solis-dev-30",
            "entry-solis-dev-90",
        ]

    def test_given_a_since_when_listing_then_window_ends_at_collection_time(self) -> None:
        # when
        report = service.list_changes(NOW - timedelta(hours=24), source=FakeAuditEventSource(), clock=_clock)

        # then
        assert report.scope.until == NOW
        assert report.collected_at == NOW

    def test_given_more_changes_than_limit_when_listing_then_marks_report_truncated(self) -> None:
        # given
        source = FakeAuditEventSource([make_event(minutes) for minutes in range(1, 6)])

        # when
        report = service.list_changes(NOW - timedelta(hours=1), limit=3, source=source, clock=_clock)

        # then
        assert len(report.changes) == 3
        assert report.truncated is True

    def test_given_exactly_limit_changes_when_listing_then_report_is_complete(self) -> None:
        # given
        source = FakeAuditEventSource([make_event(minutes) for minutes in range(1, 4)])

        # when
        report = service.list_changes(NOW - timedelta(hours=1), limit=3, source=source, clock=_clock)

        # then
        assert report.truncated is False

    def test_given_projects_when_listing_then_only_returns_their_changes(self) -> None:
        # given
        source = FakeAuditEventSource([make_event(5, "solis-dev"), make_event(6, "solis-prd")])

        # when
        report = service.list_changes(NOW - timedelta(hours=1), ["solis-prd"], source=source, clock=_clock)

        # then
        assert report.scope.projects == frozenset({"solis-prd"})
        assert [change.project_id for change in report.changes] == ["solis-prd"]

    def test_given_report_when_listing_then_names_its_source(self) -> None:
        # when
        report = service.list_changes(NOW - timedelta(hours=1), source=FakeAuditEventSource(), clock=_clock)

        # then
        assert report.source == "fake audit source"

    def test_given_unavailable_source_when_listing_then_raises_instead_of_reporting_no_change(self) -> None:
        # given
        source = FakeAuditEventSource(unavailable=True)

        # when / then
        with pytest.raises(SourceUnavailableError):
            service.list_changes(NOW - timedelta(hours=1), source=source, clock=_clock)

    def test_given_zero_limit_when_listing_then_rejects_it(self) -> None:
        with pytest.raises(ValueError, match="limit"):
            service.list_changes(NOW - timedelta(hours=1), limit=0, source=FakeAuditEventSource(), clock=_clock)


class TestListFailures:
    def test_given_failures_in_two_projects_when_listing_then_groups_them_most_recent_first(self) -> None:
        # given
        source = FakeFailureSource([make_failure(30, "solis-dev"), make_failure(5, "solis-prd")])

        # when
        report = service.list_failures(
            NOW - timedelta(hours=1), ["solis-dev", "solis-prd"], source=source, clock=_clock
        )

        # then
        assert [group.latest.project_id for group in report.groups] == ["solis-prd", "solis-dev"]
        assert report.complete is True

    def test_given_one_unreachable_project_when_listing_then_reports_it_next_to_the_others(self) -> None:
        # given
        source = FakeFailureSource([make_failure(5, "solis-dev")], unreachable=frozenset({"solis-prd"}))

        # when
        report = service.list_failures(
            NOW - timedelta(hours=1), ["solis-dev", "solis-prd"], source=source, clock=_clock
        )

        # then
        assert [item.project_id for item in report.unreachable] == ["solis-prd"]
        assert len(report.groups) == 1
        assert report.complete is False

    def test_given_a_product_filter_when_listing_then_a_noisy_product_cannot_push_it_out_of_the_limit(self) -> None:
        # given: twenty 5xx, newer than the one denial, and a limit of five entries
        denial = replace(make_failure(50), service=VPC_SC, kind=FailureKind.DENIED, task=None, perimeter="data")
        source = FakeFailureSource([make_run_failure(minutes) for minutes in range(1, 21)] + [denial])

        # when
        report = service.list_failures(
            NOW - timedelta(hours=1), ["solis-dev"], 5, source=source, clock=_clock, match=FailureFilter(service=VPC_SC)
        )

        # then
        assert [group.latest.subject for group in report.groups] == ["perimeter data"]
        assert report.complete is True

    def test_given_every_project_unreachable_when_listing_then_raises_instead_of_reporting_no_failure(self) -> None:
        # given
        source = FakeFailureSource(unreachable=frozenset({"solis-dev", "solis-prd"}))

        # when / then
        with pytest.raises(SourceUnavailableError, match="solis-prd"):
            service.list_failures(NOW - timedelta(hours=1), ["solis-dev", "solis-prd"], source=source, clock=_clock)

    def test_given_no_project_and_no_parent_when_listing_then_rejects_the_scope(self) -> None:
        with pytest.raises(InvalidScopeError, match="ORBEE_PARENT"):
            service.list_failures(NOW - timedelta(hours=1), [], source=FakeFailureSource(), clock=_clock)

    def test_given_no_project_and_a_parent_when_listing_then_reads_every_listed_project(self) -> None:
        # given
        source = FakeFailureSource([make_failure(5, "solis-prd")])
        directory = FakeProjectDirectory(["solis-dev", "solis-prd"])

        # when
        report = service.list_failures(
            NOW - timedelta(hours=1), source=source, clock=_clock, directory=directory, parent=PARENT
        )

        # then
        assert (report.scope.projects, report.discovered_under) == (frozenset({"solis-dev", "solis-prd"}), PARENT)
        assert source.calls == [["solis-dev", "solis-prd"]]

    def test_given_named_projects_and_a_parent_when_listing_then_reads_only_the_named_ones(self) -> None:
        # given
        source = FakeFailureSource()
        directory = FakeProjectDirectory(["solis-dev", "solis-prd"])

        # when
        report = service.list_failures(
            NOW - timedelta(hours=1), ["solis-dev"], source=source, clock=_clock, directory=directory, parent=PARENT
        )

        # then
        assert (source.calls, report.discovered_under) == ([["solis-dev"]], None)

    def test_given_parent_without_project_when_listing_then_rejects_the_scope(self) -> None:
        with pytest.raises(InvalidScopeError, match="no active project"):
            service.list_failures(
                NOW - timedelta(hours=1),
                source=FakeFailureSource(),
                clock=_clock,
                directory=FakeProjectDirectory([]),
                parent=PARENT,
            )

    def test_given_more_entries_than_limit_when_listing_then_marks_the_project_truncated(self) -> None:
        # given
        source = FakeFailureSource([make_failure(minutes, "solis-dev") for minutes in range(1, 6)])

        # when
        report = service.list_failures(NOW - timedelta(hours=1), ["solis-dev"], limit=3, source=source, clock=_clock)

        # then
        assert report.truncated_projects == ("solis-dev",)
        assert sum(group.count for group in report.groups) == 3

    def test_given_exactly_limit_entries_when_listing_then_report_is_complete(self) -> None:
        # given
        source = FakeFailureSource([make_failure(minutes, "solis-dev") for minutes in range(1, 4)])

        # when
        report = service.list_failures(NOW - timedelta(hours=1), ["solis-dev"], limit=3, source=source, clock=_clock)

        # then
        assert report.truncated_projects == ()

    def test_given_a_since_when_listing_then_window_ends_at_collection_time(self) -> None:
        # when
        report = service.list_failures(
            NOW - timedelta(hours=24), ["solis-dev"], source=FakeFailureSource(), clock=_clock
        )

        # then
        assert (report.scope.until, report.collected_at, report.source) == (NOW, NOW, "fake failure source")

    def test_given_zero_limit_when_listing_then_rejects_it(self) -> None:
        with pytest.raises(ValueError, match="limit"):
            service.list_failures(
                NOW - timedelta(hours=1), ["solis-dev"], limit=0, source=FakeFailureSource(), clock=_clock
            )


class TestCoverage:
    def test_given_projects_when_covering_then_reports_last_change_and_logs_access_of_each(self) -> None:
        # given
        directory = FakeProjectDirectory(["solis-dev", "solis-prd"])
        audit = FakeAuditEventSource([make_event(30, "solis-dev"), make_event(5, "solis-dev")])
        logs = FakeFailureSource(unreachable=frozenset({"solis-prd"}))

        # when
        report = service.coverage(
            PARENT, NOW - timedelta(days=7), directory=directory, audit=audit, logs=logs, clock=_clock
        )

        # then
        dev, prd = report.projects
        assert (dev.last_change, dev.logs_error) == (NOW - timedelta(minutes=5), None)
        assert (prd.last_change, prd.logs_error) == (None, "no access to the logs of solis-prd")
        assert report.blind_spots == (prd,)

    def test_given_change_in_an_unlisted_project_when_covering_then_reports_it_as_a_blind_spot(self) -> None:
        # given
        audit = FakeAuditEventSource([make_event(5, "hidden-prd")])

        # when
        report = service.coverage(
            PARENT,
            NOW - timedelta(days=7),
            directory=FakeProjectDirectory(["solis-dev"]),
            audit=audit,
            logs=FakeFailureSource(),
            clock=_clock,
        )

        # then
        assert [(project.project_id, project.listed) for project in report.blind_spots] == [("hidden-prd", False)]

    def test_given_quiet_project_when_covering_then_it_is_not_a_blind_spot(self) -> None:
        # when
        report = service.coverage(
            PARENT,
            NOW - timedelta(days=7),
            directory=FakeProjectDirectory(["solis-dev"]),
            audit=FakeAuditEventSource(),
            logs=FakeFailureSource(),
            clock=_clock,
        )

        # then
        assert report.blind_spots == ()

    def test_given_unavailable_directory_when_covering_then_raises(self) -> None:
        with pytest.raises(SourceUnavailableError):
            service.coverage(
                PARENT,
                NOW - timedelta(days=7),
                directory=FakeProjectDirectory(unavailable=True),
                audit=FakeAuditEventSource(),
                logs=FakeFailureSource(),
                clock=_clock,
            )

    def test_given_unavailable_audit_when_covering_then_reports_last_changes_as_unknown(self) -> None:
        # when
        report = service.coverage(
            PARENT,
            NOW - timedelta(days=7),
            directory=FakeProjectDirectory(["solis-dev"]),
            audit=FakeAuditEventSource(unavailable=True),
            logs=FakeFailureSource(),
            clock=_clock,
        )

        # then
        assert (report.audit_error, report.complete) == ("fake source is down", False)
        assert [project.project_id for project in report.projects] == ["solis-dev"]


class TestDoctor:
    def test_given_parent_and_audit_when_checking_then_checks_each_source_once(self) -> None:
        # given
        checker = FakePermissionChecker(
            held={
                PARENT: list(READER_PERMISSIONS),
                "projects/platform": ["bigquery.jobs.create"],
            },
            errors={"platform.orbee_audit.t": "platform.orbee_audit.t not found"},
        )

        # when
        report = service.doctor(
            parent=PARENT,
            projects=[],
            host_project="platform",
            audit_table="platform.orbee_audit.t",
            checker=checker,
            clock=_clock,
        )

        # then
        assert [(check.requirement.target, check.status) for check in report.checks] == [
            ("parent", "ok"),
            ("host_project", "ok"),
            ("audit_table", "unknown"),
        ]
        assert report.ok is False

    def test_given_projects_without_parent_when_checking_then_checks_each_project(self) -> None:
        # given
        checker = FakePermissionChecker(held={"projects/a": ["logging.logEntries.list"]})

        # when
        report = service.doctor(
            parent=None, projects=["b", "a"], host_project=None, audit_table=None, checker=checker, clock=_clock
        )

        # then
        assert [(check.resource, check.missing) for check in report.checks] == [
            ("projects/a", ("monitoring.timeSeries.list", "resourcemanager.projects.get")),
            ("projects/b", ("logging.logEntries.list", "monitoring.timeSeries.list", "resourcemanager.projects.get")),
        ]

    def test_given_nothing_configured_when_checking_then_rejects_it(self) -> None:
        with pytest.raises(InvalidScopeError, match="nothing to check"):
            service.doctor(
                parent=None,
                projects=[],
                host_project=None,
                audit_table=None,
                checker=FakePermissionChecker(),
                clock=_clock,
            )


class TestListChangesProjectByProject:
    """A source read project by project (Cloud Logging): projects discovered under the parent, access checked."""

    def test_given_a_parent_when_listing_then_reads_every_listed_project_and_the_parent_itself(self) -> None:
        # given
        org_change = replace(make_event(10), container=PARENT)
        source = FakeAuditEventSource([make_event(5, "solis-prd"), org_change, make_event(20, "other")])
        directory = FakeProjectDirectory(["solis-dev", "solis-prd"])

        # when
        report = service.list_changes(
            NOW - timedelta(hours=1),
            source=source,
            clock=_clock,
            directory=directory,
            parent=PARENT,
            logs=FakeFailureSource(),
        )

        # then
        assert [change.container for change in report.changes] == ["projects/solis-prd", PARENT]
        assert (report.scope.projects, report.discovered_under) == (frozenset({"solis-dev", "solis-prd"}), PARENT)

    def test_given_named_projects_and_a_parent_when_listing_then_reads_only_the_named_ones(self) -> None:
        # given
        source = FakeAuditEventSource([make_event(5, "solis-prd"), replace(make_event(10), container=PARENT)])

        # when
        report = service.list_changes(
            NOW - timedelta(hours=1),
            ["solis-prd"],
            source=source,
            clock=_clock,
            directory=FakeProjectDirectory(["solis-dev", "solis-prd"]),
            parent=PARENT,
        )

        # then
        assert [change.container for change in report.changes] == ["projects/solis-prd"]
        assert report.discovered_under is None

    def test_given_an_unreadable_project_when_listing_then_reports_it_and_reads_the_others(self) -> None:
        # given
        source = FakeAuditEventSource([make_event(5, "solis-dev")])
        logs = FakeFailureSource(unreachable=frozenset({"solis-prd"}))

        # when
        report = service.list_changes(
            NOW - timedelta(hours=1), ["solis-dev", "solis-prd"], source=source, clock=_clock, logs=logs
        )

        # then
        assert [item.project_id for item in report.unreachable] == ["solis-prd"]
        assert source.read_scopes[0].projects == frozenset({"solis-dev"})
        assert report.scope.projects == frozenset({"solis-dev", "solis-prd"})
        assert not report.complete

    def test_given_every_project_unreadable_when_listing_then_raises_instead_of_reporting_no_change(self) -> None:
        logs = FakeFailureSource(unreachable=frozenset({"solis-dev"}))

        with pytest.raises(SourceUnavailableError, match="solis-dev"):
            service.list_changes(
                NOW - timedelta(hours=1), ["solis-dev"], source=FakeAuditEventSource(), clock=_clock, logs=logs
            )

    def test_given_no_project_under_the_parent_when_listing_then_rejects_the_scope(self) -> None:
        with pytest.raises(InvalidScopeError, match="no active project"):
            service.list_changes(
                NOW - timedelta(hours=1),
                source=FakeAuditEventSource(),
                clock=_clock,
                directory=FakeProjectDirectory([]),
                parent=PARENT,
            )


class TestListChangesFiltered:
    def test_given_a_filter_when_listing_then_returns_only_matching_changes_and_states_it(self) -> None:
        # given
        renamed = replace(make_event(10), method="UpdateProject")
        source = FakeAuditEventSource([make_event(5), renamed])
        match = ChangeFilter(method="updateproject")

        # when
        report = service.list_changes(NOW - timedelta(hours=1), source=source, clock=_clock, match=match)

        # then
        assert [change.method for change in report.changes] == ["UpdateProject"]
        assert report.match == match


class TestListChangesBeforeAFailure:
    def test_given_an_end_when_listing_then_reads_only_the_window_before_it(self) -> None:
        # given
        source = FakeAuditEventSource([make_event(10), make_event(70), make_event(200)])

        # when
        report = service.list_changes(
            NOW - timedelta(minutes=120), source=source, clock=_clock, until=NOW - timedelta(minutes=60)
        )

        # then
        assert [change.log_entry_id for change in report.changes] == ["entry-solis-dev-70"]
        assert (report.scope.until, report.collected_at) == (NOW - timedelta(minutes=60), NOW)
