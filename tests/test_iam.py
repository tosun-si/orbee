from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from google.api_core.exceptions import NotFound, PermissionDenied

from orbee.adapters.iam import GcpPermissionChecker
from orbee.core.errors import SourceUnavailableError
from orbee.core.permissions import Target


class _ResourceManager:
    def __init__(self, held: list[str] | None = None, error: Exception | None = None) -> None:
        self._held, self._error = held or [], error
        self.calls: list[str] = []

    def test_iam_permissions(self, *, resource: str, permissions: list[str]):
        self.calls.append(resource)
        if self._error:
            raise self._error
        return SimpleNamespace(permissions=[p for p in permissions if p in self._held])


class _BigQuery:
    def __init__(self, held: list[str] | None = None, error: Exception | None = None) -> None:
        self._held, self._error = held or [], error

    def test_iam_permissions(self, table: str, permissions: list[str]) -> dict[str, Any]:
        if self._error:
            raise self._error
        return {"permissions": [p for p in permissions if p in self._held]} if self._held else {}


def _checker(organizations=None, folders=None, projects=None, bigquery=None) -> GcpPermissionChecker:
    return GcpPermissionChecker(
        organizations or _ResourceManager(),
        folders or _ResourceManager(),
        projects or _ResourceManager(),
        bigquery or _BigQuery(),
    )


class TestGcpPermissionChecker:
    @pytest.mark.parametrize(
        ("resource", "client"),
        [
            # --- Case 1: organization ---
            ("organizations/1", "organizations"),
            # --- Case 2: folder ---
            ("folders/2", "folders"),
            # --- Case 3: project ---
            ("projects/p", "projects"),
        ],
    )
    def test_given_resource_manager_resource_when_checking_then_asks_the_matching_client(
        self, resource: str, client: str
    ) -> None:
        # given
        clients = {
            name: _ResourceManager(held=["logging.logEntries.list"])
            for name in ("organizations", "folders", "projects")
        }

        # when
        held = _checker(**clients).held(
            Target.PARENT, resource, ["logging.logEntries.list", "resourcemanager.folders.get"]
        )

        # then
        assert held == ["logging.logEntries.list"]
        assert clients[client].calls == [resource]

    def test_given_audit_table_when_checking_then_asks_bigquery(self) -> None:
        # given
        checker = _checker(bigquery=_BigQuery(held=["bigquery.tables.getData"]))

        # when
        held = checker.held(Target.AUDIT_TABLE, "p.d.t", ["bigquery.tables.get", "bigquery.tables.getData"])

        # then
        assert held == ["bigquery.tables.getData"]

    def test_given_no_permission_on_audit_table_when_checking_then_returns_none(self) -> None:
        # BigQuery omits the permissions key when none is held
        assert _checker().held(Target.AUDIT_TABLE, "p.d.t", ["bigquery.tables.get"]) == []

    def test_given_missing_audit_table_when_checking_then_points_at_the_sink(self) -> None:
        # given
        checker = _checker(bigquery=_BigQuery(error=NotFound("missing")))

        # when / then
        with pytest.raises(SourceUnavailableError, match="org-setup"):
            checker.held(Target.AUDIT_TABLE, "p.d.t", ["bigquery.tables.get"])

    def test_given_invisible_folder_when_checking_then_raises_source_unavailable(self) -> None:
        # given
        checker = _checker(folders=_ResourceManager(error=PermissionDenied("denied")))

        # when / then
        with pytest.raises(SourceUnavailableError, match="not visible"):
            checker.held(Target.PARENT, "folders/2", ["resourcemanager.folders.get"])
