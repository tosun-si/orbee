from __future__ import annotations

from datetime import timedelta

import anyio
import pytest
from mcp.client import Client

from orbee import payloads, service
from orbee.core.errors import InvalidFailureError
from orbee.core.failures import CLOUD_RUN, COMPOSER, NO_FAILURE_FILTER, FailureFilter, FailureKind
from orbee.mcp import build_server
from tests.conftest import NOW, FakeFailureSource, make_failure, make_run_failure
from tests.test_cli import _fake_services


def _clock():
    return NOW


def _report(failures, match: FailureFilter = NO_FAILURE_FILTER):
    return service.list_failures(
        NOW - timedelta(hours=1),
        ["solis-dev", "solis-prd"],
        source=FakeFailureSource(failures),
        clock=_clock,
        match=match,
    )


class TestFailureFilter:
    def test_given_a_product_and_kind_when_listing_then_keeps_only_those_failures(self) -> None:
        # given
        failures = [
            make_failure(5),
            make_run_failure(6),
            make_run_failure(7, source_log="run.googleapis.com/stderr", http_status=None),
        ]

        # when
        report = _report(failures, FailureFilter(service=CLOUD_RUN, kind=FailureKind.REQUEST))

        # then
        assert [(group.latest.service, group.latest.kind) for group in report.groups] == [
            (CLOUD_RUN, FailureKind.REQUEST)
        ]

    def test_given_a_workload_text_when_listing_then_matches_it_in_any_case(self) -> None:
        report = _report(
            [make_run_failure(5, workload="keycloak"), make_run_failure(6, workload="api")],
            FailureFilter(workload="KEY"),
        )

        assert [group.latest.workload for group in report.groups] == ["keycloak"]

    def test_given_an_unknown_product_when_building_then_rejects_it(self) -> None:
        with pytest.raises(InvalidFailureError, match="cloud_run"):
            FailureFilter(service="gke")


class TestFailuresPayload:
    def test_given_compact_mode_when_building_then_keeps_headlines_and_drops_messages_and_empty_fields(self) -> None:
        payload = payloads.failures(_report([make_failure(5)]), detail=False)

        [group] = payload["failures"]
        assert "message" not in group
        assert group["headline"] == "Task failed with exception"
        assert "http_status" not in group

    def test_given_max_groups_when_building_then_keeps_the_most_recent_and_summarizes_all(self) -> None:
        # given
        failures = [make_run_failure(5, workload="a"), make_run_failure(6, workload="b"), make_failure(7, "solis-prd")]

        # when
        payload = payloads.failures(_report(failures), max_groups=1)

        # then
        assert (payload["groups_total"], payload["groups_shown"]) == (3, 1)
        assert payload["failures"][0]["workload"] == "a"
        assert {(row["project_id"], row["service"], row["groups"]) for row in payload["summary"]} == {
            ("solis-dev", CLOUD_RUN, 2),
            ("solis-prd", COMPOSER, 1),
        }


class TestListFailuresTool:
    def test_given_filters_when_calling_then_returns_compact_matching_groups(self) -> None:
        # given
        failure_source = FakeFailureSource([make_run_failure(5), make_failure(6)])
        server = build_server(lambda **kwargs: _fake_services(failure_source=failure_source, **kwargs), lambda: NOW)

        async def call():
            async with Client(server) as client:
                return await client.call_tool(
                    "list_failures",
                    {"projects": ["solis-dev"], "since": "1h", "service": "cloud_run", "kind": "request"},
                )

        # when
        result = anyio.run(call)

        # then
        assert result.is_error is False
        payload = result.structured_content
        [group] = payload["failures"]
        assert (group["service"], "message" in group) == ("cloud_run", False)
        assert payload["filter"] == {"service": "cloud_run", "kind": "request", "workload": None}
