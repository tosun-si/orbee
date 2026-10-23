from __future__ import annotations

from datetime import timedelta

import pytest

from orbee import service
from orbee.core.errors import SourceUnavailableError
from tests.conftest import NOW, FakeAuditEventSource, make_event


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
