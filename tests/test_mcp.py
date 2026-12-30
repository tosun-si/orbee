from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from typing import Any

import anyio
import pytest
from mcp.client import Client
from mcp.client.extension import advertise
from mcp.client.stdio import StdioServerParameters
from mcp.server.apps import APP_MIME_TYPE, EXTENSION_ID

from orbee import incident_app
from orbee.core.changes import AuditSource
from orbee.mcp import build_server
from tests.conftest import FakeAuditEventSource, FakeFailureSource, make_event, make_failure
from tests.test_cli import _fake_services

NOW = datetime.now(UTC)


_APPS_CLIENT = [advertise(EXTENSION_ID, {"mimeTypes": [APP_MIME_TYPE]})]


def _call(tool: str, arguments: dict[str, Any], extensions: list | None = None, **sources: Any):
    server = build_server(lambda **kwargs: _fake_services(**sources, **kwargs), lambda: NOW)

    async def call():
        async with Client(server, extensions=extensions) as client:
            return await client.call_tool(tool, arguments)

    return anyio.run(call)


class TestTools:
    def test_given_server_when_listing_tools_then_every_tool_is_read_only(self) -> None:
        # given
        server = build_server(_fake_services, lambda: NOW)

        async def list_tools():
            async with Client(server) as client:
                return (await client.list_tools()).tools

        # when
        tools = anyio.run(list_tools)

        # then
        assert {tool.name for tool in tools} == {
            "bigquery_costs",
            "check_access",
            "coverage",
            "doctor",
            "find_waste",
            "investigate_incident",
            "list_access",
            "list_changes",
            "list_failures",
            "morning_brief",
        }
        assert all(tool.annotations.read_only_hint and not tool.annotations.destructive_hint for tool in tools)


class TestListChangesTool:
    def test_given_changes_when_calling_then_returns_them_with_the_answer_contract(self) -> None:
        # given
        source = FakeAuditEventSource([make_event(5, now=NOW)])

        # when
        result = _call("list_changes", {"since": "1h"}, source=source)

        # then
        assert result.is_error is False
        payload = result.structured_content
        assert payload["source"] == "fake audit source"
        assert payload["since"] == (NOW - timedelta(hours=1)).isoformat()
        assert payload["collected_at"] is not None
        assert len(payload["changes"]) == 1

    def test_given_a_source_when_calling_then_reads_the_audit_logs_there(self) -> None:
        # given
        requested = []

        def services(audit_source=None):
            requested.append(audit_source)
            return _fake_services()

        server = build_server(services, lambda: NOW)

        async def call():
            async with Client(server) as client:
                return await client.call_tool("list_changes", {"source": "bigquery"})

        # when
        result = anyio.run(call)

        # then
        assert result.is_error is False
        assert requested == [AuditSource.BIGQUERY]

    def test_given_an_end_and_a_window_when_calling_then_returns_compact_changes_before_it(self) -> None:
        # given
        source = FakeAuditEventSource([make_event(10, now=NOW), make_event(70, now=NOW)])
        until = (NOW - timedelta(minutes=60)).replace(tzinfo=None).isoformat()

        # when
        result = _call("list_changes", {"since": "30m", "until": until}, source=source)

        # then
        assert result.is_error is False
        payload = result.structured_content
        [change] = payload["changes"]
        assert change["timestamp"] == (NOW - timedelta(minutes=70)).isoformat()
        assert "log_entry_id" not in change and "service" not in change
        assert payload["summary"] == [{"where": "solis-dev", "method": change["method"], "changes": 1}]

    def test_given_invalid_window_when_calling_then_returns_a_tool_error(self) -> None:
        # when
        result = _call("list_changes", {"since": "2w"})

        # then
        assert result.is_error is True
        assert "30m, 24h or 7d" in result.content[0].text

    def test_given_unavailable_source_when_calling_then_returns_a_tool_error_not_an_empty_answer(self) -> None:
        # when
        result = _call("list_changes", {}, source=FakeAuditEventSource(unavailable=True))

        # then
        assert result.is_error is True
        assert "fake source is down" in result.content[0].text


class TestListFailuresTool:
    def test_given_one_unreachable_project_when_calling_then_reports_it_as_incomplete(self) -> None:
        # given
        failure_source = FakeFailureSource([make_failure(5, now=NOW)], unreachable=frozenset({"solis-prd"}))

        # when
        result = _call(
            "list_failures", {"projects": ["solis-dev", "solis-prd"], "since": "1h"}, failure_source=failure_source
        )

        # then
        payload = result.structured_content
        assert (result.is_error, payload["complete"]) == (False, False)
        assert [item["project_id"] for item in payload["unreachable"]] == ["solis-prd"]
        assert [failure["task_id"] for failure in payload["failures"]] == ["load_orders"]

    def test_given_every_project_unreachable_when_calling_then_returns_a_tool_error(self) -> None:
        # given
        failure_source = FakeFailureSource(unreachable=frozenset({"solis-prd"}))

        # when
        result = _call("list_failures", {"projects": ["solis-prd"]}, failure_source=failure_source)

        # then
        assert result.is_error is True
        assert "no access to the logs of solis-prd" in result.content[0].text

    @pytest.mark.parametrize(
        "arguments",
        [
            # --- Case 1: no project and no organization configured ---
            {},
            # --- Case 2: an empty project list and no organization configured ---
            {"projects": []},
            # --- Case 3: a limit out of range ---
            {"projects": ["solis-dev"], "limit": 0},
        ],
    )
    def test_given_invalid_arguments_when_calling_then_rejects_them(self, arguments: dict[str, Any]) -> None:
        # when
        result = _call("list_failures", arguments)

        # then
        assert result.is_error is True


class TestInvestigateIncidentApp:
    def test_given_server_when_listing_then_binds_the_incident_tool_to_its_view(self) -> None:
        # given
        server = build_server(_fake_services, lambda: NOW)

        async def list_both():
            async with Client(server) as client:
                tools = (await client.list_tools()).tools
                view = await client.read_resource(incident_app.VIEW_URI)
                return tools, view

        # when
        tools, view = anyio.run(list_both)

        # then
        incident = next(tool for tool in tools if tool.name == "investigate_incident")
        assert incident.meta["ui"]["resourceUri"] == incident_app.VIEW_URI
        assert view.contents[0].mime_type == APP_MIME_TYPE
        assert "ui/initialize" in view.contents[0].text

    def test_given_a_client_with_mcp_apps_when_calling_then_hands_the_page_to_the_view_only(self) -> None:
        # given
        failure_source = FakeFailureSource([make_failure(5, now=NOW)])

        # when
        result = _call(
            "investigate_incident", {"project": "solis-dev"}, extensions=_APPS_CLIENT, failure_source=failure_source
        )

        # then
        assert result.is_error is False
        page = result.meta[incident_app.PAGE_META_KEY]
        assert page.startswith("<!doctype html>") and "<svg" in page
        assert result.structured_content["project"] == "solis-dev"
        assert "<!doctype html>" not in result.content[0].text

    def test_given_a_client_without_mcp_apps_when_calling_then_returns_the_answer_without_the_page(self) -> None:
        # given
        failure_source = FakeFailureSource([make_failure(5, now=NOW)])

        # when
        result = _call("investigate_incident", {"project": "solis-dev"}, failure_source=failure_source)

        # then
        assert result.is_error is False
        assert not (result.meta or {}).get(incident_app.PAGE_META_KEY)
        assert json.loads(result.content[0].text) == result.structured_content

    def test_given_an_unreadable_project_when_calling_then_returns_a_tool_error_not_a_page(self) -> None:
        # given
        failure_source = FakeFailureSource(unreachable=frozenset({"solis-dev"}))

        # when
        result = _call(
            "investigate_incident", {"project": "solis-dev"}, extensions=_APPS_CLIENT, failure_source=failure_source
        )

        # then
        assert result.is_error is True
        assert not (result.meta or {}).get(incident_app.PAGE_META_KEY)


class TestStdioServer:
    def test_given_orbee_mcp_command_when_a_client_connects_over_stdio_then_lists_tools_without_settings(
        self, monkeypatch
    ) -> None:
        # given: settings are read on the first tool call, not at startup
        monkeypatch.delenv("ORBEE_PROJECT", raising=False)
        params = StdioServerParameters(command=sys.executable, args=["-m", "orbee", "mcp"])

        async def list_tools():
            async with Client(params) as client:
                return (await client.list_tools()).tools

        # when
        tools = anyio.run(list_tools)

        # then
        assert {tool.name for tool in tools} == {
            "bigquery_costs",
            "check_access",
            "coverage",
            "doctor",
            "find_waste",
            "investigate_incident",
            "list_access",
            "list_changes",
            "list_failures",
            "morning_brief",
        }
