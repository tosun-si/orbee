from __future__ import annotations

from datetime import timedelta

from orbee.adapters.bigquery import build_changes_query, build_last_change_query
from orbee.core.changes import NOT_CHANGES
from orbee.core.scope import Scope
from tests.conftest import NOW


class TestBuildChangesQuery:
    def test_given_scope_when_building_then_binds_every_value_as_parameter(self) -> None:
        # given
        scope = Scope(since=NOW - timedelta(hours=24), until=NOW, projects=frozenset({"b-prd", "a-dev"}))

        # when
        _, parameters = build_changes_query("p.orbee_audit.cloudaudit_googleapis_com_activity", scope, 201)

        # then
        values = {parameter.name: getattr(parameter, "values", None) or parameter.value for parameter in parameters}
        assert values == {
            "since": scope.since,
            "until": NOW,
            "projects": ["a-dev", "b-prd"],
            "limit": 201,
            "not_changes": list(NOT_CHANGES),
            "method": None,
            "resource": None,
            "actor": None,
        }

    def test_given_table_when_building_then_queries_it(self) -> None:
        # given
        scope = Scope(since=NOW - timedelta(hours=1), until=NOW)

        # when
        sql, _ = build_changes_query("p.orbee_audit.cloudaudit_googleapis_com_activity", scope, 10)

        # then
        assert "FROM `p.orbee_audit.cloudaudit_googleapis_com_activity`" in sql


class TestBuildLastChangeQuery:
    def test_given_window_when_building_then_groups_by_project_within_it(self) -> None:
        # given
        scope = Scope(since=NOW - timedelta(days=7), until=NOW)

        # when
        sql, parameters = build_last_change_query("p.orbee_audit.cloudaudit_googleapis_com_activity", scope)

        # then
        assert "GROUP BY project_id" in sql
        values = {parameter.name: getattr(parameter, "values", None) or parameter.value for parameter in parameters}
        assert values == {"since": scope.since, "until": NOW, "not_changes": list(NOT_CHANGES)}
