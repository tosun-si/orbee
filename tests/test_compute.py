from __future__ import annotations

import json
from typing import Any

import pytest

from orbee.adapters.compute import COMPUTE_API, ComputeSharedVpcSource
from orbee.core.errors import SourceUnavailableError


class FakeResponse:
    def __init__(self, status_code: int, body: dict[str, Any] | None = None) -> None:
        self.status_code = status_code
        self.content = json.dumps(body).encode() if body is not None else b""
        self.text = self.content.decode()

    def json(self) -> Any:
        return json.loads(self.content)


def _source(response: FakeResponse | Exception, urls: list[str] | None = None) -> ComputeSharedVpcSource:
    def get(url: str, timeout: float) -> FakeResponse:
        if urls is not None:
            urls.append(url)
        if isinstance(response, Exception):
            raise response
        return response

    return ComputeSharedVpcSource(get)


def _error(code: int, reason: str, message: str = "denied") -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "errors": [{"reason": reason, "message": message}]}}


class TestHostProject:
    def test_given_a_service_project_when_reading_then_returns_its_host(self) -> None:
        # given
        urls: list[str] = []
        source = _source(FakeResponse(200, {"kind": "compute#project", "name": "net-host"}), urls)

        # when
        host = source.host_project("app-dev")

        # then
        assert host == "net-host"
        assert urls == [f"{COMPUTE_API}/projects/app-dev/getXpnHost"]

    def test_given_no_content_when_reading_then_the_project_has_no_host(self) -> None:
        assert _source(FakeResponse(204)).host_project("app-dev") is None

    def test_given_compute_disabled_when_reading_then_the_project_has_no_host(self) -> None:
        # given
        body = {
            "error": {
                "code": 403,
                "message": "Compute Engine API has not been used in project 1 before or it is disabled.",
                "errors": [{"reason": "accessNotConfigured"}],
                "details": [{"reason": "SERVICE_DISABLED"}],
            }
        }

        # when
        host = _source(FakeResponse(403, body)).host_project("app-dev")

        # then
        assert host is None

    def test_given_a_missing_permission_when_reading_then_names_it(self) -> None:
        with pytest.raises(SourceUnavailableError, match=r"compute\.projects\.get"):
            _source(FakeResponse(403, _error(403, "forbidden"))).host_project("app-dev")

    def test_given_an_unknown_project_when_reading_then_says_not_found(self) -> None:
        with pytest.raises(SourceUnavailableError, match="not found"):
            _source(FakeResponse(404, _error(404, "notFound", "was not found"))).host_project("nope")

    def test_given_a_server_error_when_reading_then_raises_with_the_message(self) -> None:
        with pytest.raises(SourceUnavailableError, match="backend error"):
            _source(FakeResponse(500, _error(500, "backendError", "backend error"))).host_project("app-dev")

    def test_given_a_transport_error_when_reading_then_raises_source_unavailable(self) -> None:
        with pytest.raises(SourceUnavailableError, match="connection reset"):
            _source(ConnectionError("connection reset")).host_project("app-dev")
