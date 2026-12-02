from __future__ import annotations

import re
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from google.api_core.exceptions import PermissionDenied, ResourceExhausted
from google.cloud.audit.audit_log_pb2 import AuditLog, AuthenticationInfo
from google.protobuf.any_pb2 import Any as AnyProto

from orbee.adapters.cloud_logging_audit import CloudLoggingAuditEventSource, build_activity_filter, to_change_event
from orbee.core.changes import ChangeFilter
from orbee.core.errors import InvalidScopeError, SourceUnavailableError
from orbee.core.scope import Scope
from tests.conftest import NOW

PARENT = "organizations/123456789012"
WINDOW = Scope(since=NOW - timedelta(hours=1), until=NOW, projects=frozenset({"solis-dev", "solis-prd"}))


def _entry(container: str = "projects/solis-dev", minutes_ago: int = 0, payload: Any = None):
    return SimpleNamespace(
        timestamp=NOW - timedelta(minutes=minutes_ago),
        log_name=f"{container}/logs/cloudaudit.googleapis.com%2Factivity",
        insert_id=f"{container}-{minutes_ago}",
        payload={
            "serviceName": "run.googleapis.com",
            "methodName": "google.cloud.run.v2.Services.UpdateService",
            "resourceName": "projects/solis-dev/locations/europe-west1/services/api",
            "authenticationInfo": {"principalEmail": "alice@example.com"},
        }
        if payload is None
        else payload,
    )


def _bounds(query: str) -> tuple[datetime, datetime]:
    since = re.search(r'timestamp>="([^"]+)"', query).group(1)
    until = re.search(r'timestamp<"([^"]+)"', query).group(1)
    return datetime.fromisoformat(since), datetime.fromisoformat(until)


class _Client:
    """Returns, most recent first, the entries written to the containers named in resource_names."""

    def __init__(self, entries: list[Any] | None = None, errors: list[Exception] | None = None) -> None:
        self._entries = entries or []
        self._errors = list(errors or [])
        self.calls: list[list[str]] = []

    def list_entries(self, *, resource_names: list[str], max_results: int, filter_: str, **_: Any):
        self.calls.append(resource_names)
        if self._errors:
            raise self._errors.pop(0)
        since, until = _bounds(filter_)
        matching = [
            entry
            for entry in self._entries
            if entry.log_name.split("/logs/")[0] in resource_names and since <= entry.timestamp < until
        ]
        return iter(sorted(matching, key=lambda entry: entry.timestamp, reverse=True)[:max_results])


class TestBuildActivityFilter:
    def test_given_a_window_when_building_then_reads_only_admin_activity_in_it(self) -> None:
        query = build_activity_filter(WINDOW.since, WINDOW.until)

        assert 'log_id("cloudaudit.googleapis.com/activity")' in query
        assert f'timestamp>="{WINDOW.since.isoformat()}"' in query
        assert f'timestamp<"{WINDOW.until.isoformat()}"' in query

    def test_given_a_window_when_building_then_leaves_out_what_changes_nothing(self) -> None:
        query = build_activity_filter(WINDOW.since, WINDOW.until)

        assert 'NOT protoPayload.methodName="google.cloud.apigee.v1.RuntimeService.ReportInstanceStatus"' in query


class TestBuildActivityFilterWithMatch:
    def test_given_a_filter_when_building_then_narrows_each_field_set_at_the_source(self) -> None:
        query = build_activity_filter(WINDOW.since, WINDOW.until, ChangeFilter(method="UpdateProject", actor="alice@"))

        assert 'protoPayload.methodName:"UpdateProject"' in query
        assert 'protoPayload.authenticationInfo.principalEmail:"alice@"' in query
        assert "protoPayload.resourceName:" not in query

    def test_given_quotes_in_a_filter_when_building_then_escapes_them(self) -> None:
        query = build_activity_filter(WINDOW.since, WINDOW.until, ChangeFilter(resource='a"b'))

        assert 'protoPayload.resourceName:"a\\"b"' in query


class TestToChangeEvent:
    def test_given_a_project_entry_when_mapping_then_reads_who_did_what_where(self) -> None:
        change = to_change_event(_entry())

        assert (change.container, change.project_id, change.actor) == (
            "projects/solis-dev",
            "solis-dev",
            "alice@example.com",
        )
        assert (change.service, change.method) == ("run.googleapis.com", "google.cloud.run.v2.Services.UpdateService")

    def test_given_an_organization_entry_when_mapping_then_container_is_the_organization(self) -> None:
        change = to_change_event(_entry(PARENT))

        assert (change.container, change.project_id) == (PARENT, None)

    def test_given_a_payload_the_client_could_not_decode_when_mapping_then_unpacks_the_audit_log(self) -> None:
        # given
        payload = AnyProto()
        payload.Pack(
            AuditLog(
                service_name="iam.googleapis.com",
                method_name="google.iam.admin.v1.CreateRole",
                resource_name=f"{PARENT}/roles/orbeeReader",
                authentication_info=AuthenticationInfo(principal_email="sa-tf@example.iam.gserviceaccount.com"),
            )
        )

        # when
        change = to_change_event(_entry(PARENT, payload=payload))

        # then
        assert (change.method, change.actor) == (
            "google.iam.admin.v1.CreateRole",
            "sa-tf@example.iam.gserviceaccount.com",
        )

    def test_given_no_principal_when_mapping_then_actor_is_unknown_not_guessed(self) -> None:
        change = to_change_event(_entry(payload={"serviceName": "iam.googleapis.com", "methodName": "SetIamPolicy"}))

        assert (change.actor, change.resource_name) == (None, "")


class TestListChanges:
    def test_given_projects_and_a_parent_when_listing_then_reads_both_most_recent_first(self) -> None:
        # given
        client = _Client([_entry("projects/solis-prd", 20), _entry(PARENT, 5), _entry("projects/solis-dev", 10)])

        # when
        changes = CloudLoggingAuditEventSource(client).list_changes(WINDOW, limit=10, containers=[PARENT])

        # then
        assert [change.container for change in changes] == [PARENT, "projects/solis-dev", "projects/solis-prd"]
        assert client.calls == [["projects/solis-dev", "projects/solis-prd", PARENT]]

    def test_given_several_batches_when_listing_then_keeps_the_most_recent_across_them(self) -> None:
        # given
        client = _Client(
            [_entry("projects/solis-dev", 2), _entry("projects/solis-dev", 3), _entry("projects/solis-prd", 1)]
        )
        source = CloudLoggingAuditEventSource(client, batch_size=1)

        # when
        changes = source.list_changes(WINDOW, limit=2)

        # then
        assert [change.log_entry_id for change in changes] == ["projects/solis-prd-1", "projects/solis-dev-2"]
        assert sorted(client.calls) == [["projects/solis-dev"], ["projects/solis-prd"]]

    def test_given_no_project_when_listing_then_rejects_the_scope(self) -> None:
        with pytest.raises(InvalidScopeError, match="ORBEE_PARENT"):
            CloudLoggingAuditEventSource(_Client()).list_changes(Scope(since=WINDOW.since, until=NOW), limit=10)

    def test_given_no_access_when_listing_then_raises_instead_of_reporting_no_change(self) -> None:
        source = CloudLoggingAuditEventSource(_Client(errors=[PermissionDenied("denied")]))

        with pytest.raises(SourceUnavailableError, match=r"roles/logging\.viewer"):
            source.list_changes(WINDOW, limit=10)


class TestLongWindow:
    """A long window is read in time slices, in parallel, within a budget of calls."""

    def test_given_a_long_window_when_listing_then_reads_slices_and_keeps_the_most_recent(self) -> None:
        # given
        entries = [_entry("projects/solis-dev", minutes_ago=days * 24 * 60) for days in (1, 50, 90, 150)]
        client = _Client(entries)
        source = CloudLoggingAuditEventSource(client, slice_span=timedelta(days=20))
        scope = Scope(since=NOW - timedelta(days=200), until=NOW, projects=frozenset({"solis-dev"}))

        # when
        changes = source.list_changes(scope, limit=3)

        # then
        assert len(client.calls) == 10
        assert [change.timestamp for change in changes] == [entry.timestamp for entry in entries[:3]]

    def test_given_many_batches_when_listing_then_slices_stay_within_the_call_budget(self) -> None:
        # given
        client = _Client()
        source = CloudLoggingAuditEventSource(client, batch_size=1, slice_span=timedelta(days=1), call_budget=6)
        scope = Scope(since=NOW - timedelta(days=30), until=NOW, projects=frozenset({"a", "b", "c"}))

        # when
        source.list_changes(scope, limit=10)

        # then
        assert len(client.calls) == 6

    def test_given_a_throttled_read_when_listing_then_waits_and_retries(self) -> None:
        # given
        waits: list[float] = []
        client = _Client([_entry(minutes_ago=1)], errors=[ResourceExhausted("quota"), ResourceExhausted("quota")])
        source = CloudLoggingAuditEventSource(client, sleep=waits.append)

        # when
        changes = source.list_changes(WINDOW, limit=10)

        # then
        assert (len(changes), waits) == (1, [1, 2])

    def test_given_a_read_still_throttled_when_listing_then_raises_instead_of_reporting_no_change(self) -> None:
        client = _Client(errors=[ResourceExhausted("quota")] * 3)
        source = CloudLoggingAuditEventSource(client, retries=2, sleep=lambda _: None)

        with pytest.raises(SourceUnavailableError, match="quota"):
            source.list_changes(WINDOW, limit=10)


class TestLastChangePerProject:
    def test_given_projects_when_reading_then_returns_the_latest_change_of_each_that_has_one(self) -> None:
        # given
        client = _Client([_entry("projects/solis-dev", 30), _entry("projects/solis-dev", 5)])

        # when
        latest = CloudLoggingAuditEventSource(client).last_change_per_project(WINDOW)

        # then
        assert latest == {"solis-dev": NOW - timedelta(minutes=5)}
