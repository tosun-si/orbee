from __future__ import annotations

from datetime import timedelta

import pytest

from orbee import service
from orbee.core.errors import InvalidScopeError, SourceUnavailableError
from tests.conftest import NOW, FakeAuditEventSource, FakeFailureSource, make_event, make_failure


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

    def test_given_every_project_unreachable_when_listing_then_raises_instead_of_reporting_no_failure(self) -> None:
        # given
        source = FakeFailureSource(unreachable=frozenset({"solis-dev", "solis-prd"}))

        # when / then
        with pytest.raises(SourceUnavailableError, match="solis-prd"):
            service.list_failures(NOW - timedelta(hours=1), ["solis-dev", "solis-prd"], source=source, clock=_clock)

    def test_given_no_project_when_listing_then_rejects_the_scope(self) -> None:
        with pytest.raises(InvalidScopeError, match="at least one project"):
            service.list_failures(NOW - timedelta(hours=1), [], source=FakeFailureSource(), clock=_clock)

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
