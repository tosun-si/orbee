from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from orbee.core.changes import ChangeFilter
from orbee.core.coverage import ProjectRef, build_coverage
from orbee.core.errors import InvalidChangeEventError, InvalidScopeError
from orbee.core.evidence import log_entry_url
from orbee.core.scope import Scope, parse_parent
from tests.conftest import NOW, make_event


class TestChangeEvent:
    def test_given_project_container_when_reading_project_id_then_returns_it(self) -> None:
        assert make_event(5, "solis-dev").project_id == "solis-dev"

    @pytest.mark.parametrize("container", ["folders/123", "organizations/456"])
    def test_given_non_project_container_when_reading_project_id_then_returns_none(self, container: str) -> None:
        assert replace(make_event(5), container=container).project_id is None

    def test_given_naive_timestamp_when_creating_then_raises(self) -> None:
        with pytest.raises(InvalidChangeEventError):
            replace(make_event(5), timestamp=NOW.replace(tzinfo=None))

    @pytest.mark.parametrize("field_name", ["container", "service", "method", "log_entry_id"])
    def test_given_empty_required_field_when_creating_then_raises(self, field_name: str) -> None:
        with pytest.raises(InvalidChangeEventError):
            replace(make_event(5), **{field_name: ""})


class TestScope:
    def test_given_since_after_until_when_creating_then_raises(self) -> None:
        with pytest.raises(InvalidScopeError):
            Scope(since=NOW, until=NOW - timedelta(hours=1))

    def test_given_naive_bounds_when_creating_then_raises(self) -> None:
        naive = NOW.replace(tzinfo=None)
        with pytest.raises(InvalidScopeError):
            Scope(since=naive - timedelta(hours=1), until=naive)

    def test_given_blank_project_when_creating_then_raises(self) -> None:
        with pytest.raises(InvalidScopeError):
            Scope(since=NOW - timedelta(hours=1), until=NOW, projects=frozenset({" "}))


class TestLogEntryUrl:
    def test_given_project_change_when_linking_then_targets_the_entry_in_its_project(self) -> None:
        # when
        url = log_entry_url(make_event(5, "solis-prd"))

        # then
        assert url is not None
        assert url.endswith("?project=solis-prd")
        assert "insertId%3D%22entry-solis-prd-5%22" in url

    def test_given_folder_change_when_linking_then_returns_none(self) -> None:
        assert log_entry_url(replace(make_event(5), container="folders/1")) is None


class TestParseParent:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            # --- Case 1: bare organization number ---
            ("123456789012", "organizations/123456789012"),
            # --- Case 2: organization resource name ---
            ("organizations/123456789012", "organizations/123456789012"),
            # --- Case 3: folder resource name ---
            (" folders/123 ", "folders/123"),
        ],
    )
    def test_given_parent_when_parsing_then_returns_resource_name(self, value: str, expected: str) -> None:
        assert parse_parent(value) == expected

    @pytest.mark.parametrize("value", ["example.com", "projects/solis-dev", "folders/", ""])
    def test_given_invalid_parent_when_parsing_then_raises(self, value: str) -> None:
        with pytest.raises(InvalidScopeError):
            parse_parent(value)


class TestBuildCoverage:
    def test_given_listed_and_audit_only_projects_when_building_then_merges_them_sorted(self) -> None:
        # when
        projects = build_coverage(
            [ProjectRef("b-prd", "B prod"), ProjectRef("a-dev", "A dev")],
            {"a-dev": NOW, "z-hidden": NOW},
            {"a-dev": None, "b-prd": "denied", "z-hidden": None},
        )

        # then
        assert [(p.project_id, p.listed, p.blind_spot) for p in projects] == [
            ("a-dev", True, False),
            ("b-prd", True, True),
            ("z-hidden", False, True),
        ]


class TestChangeFilter:
    def test_given_texts_in_any_case_when_matching_then_keeps_changes_containing_all_of_them(self) -> None:
        change = make_event(5, "solis-dev")

        assert ChangeFilter(method="updateservice", resource="SOLIS-DEV", actor="alice@").matches(change)
        assert not ChangeFilter(method="UpdateService", actor="bob@").matches(change)

    def test_given_no_actor_when_filtering_on_actor_then_does_not_match(self) -> None:
        change = replace(make_event(5), actor=None)

        assert not ChangeFilter(actor="alice").matches(change)

    def test_given_a_blank_text_when_building_then_rejects_it(self) -> None:
        with pytest.raises(InvalidScopeError, match="method"):
            ChangeFilter(method="  ")
