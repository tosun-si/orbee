from __future__ import annotations

from types import SimpleNamespace

import pytest
from google.api_core.exceptions import PermissionDenied
from google.cloud import resourcemanager_v3

from orbee.adapters.resource_manager import ResourceManagerProjectDirectory
from orbee.core.errors import SourceUnavailableError

ACTIVE = resourcemanager_v3.Project.State.ACTIVE
DELETE_REQUESTED = resourcemanager_v3.Project.State.DELETE_REQUESTED
FOLDER_ACTIVE = resourcemanager_v3.Folder.State.ACTIVE


def _project(project_id: str, parent: str, state=ACTIVE):
    return SimpleNamespace(project_id=project_id, display_name=project_id.upper(), parent=parent, state=state)


class _Projects:
    def __init__(self, projects: list[SimpleNamespace], error: Exception | None = None) -> None:
        self._projects, self._error = projects, error

    def search_projects(self, query: str):
        if self._error:
            raise self._error
        return iter(self._projects)

    def get_project(self, name: str):
        if self._error:
            raise self._error
        return next(project for project in self._projects if f"projects/{project.project_id}" == name)


class _Folders:
    def __init__(self, tree: dict[str, str]) -> None:
        self._tree = tree  # folder name → parent

    def get_folder(self, name: str):
        return SimpleNamespace(name=name, parent=self._tree[name])

    def search_folders(self, query: str):
        return iter(
            SimpleNamespace(name=name, parent=parent, state=FOLDER_ACTIVE) for name, parent in self._tree.items()
        )


class TestResourceManagerProjectDirectory:
    def test_given_nested_folders_when_listing_then_returns_every_active_project_below_sorted(self) -> None:
        # given
        projects = _Projects(
            [
                _project("z-root", "organizations/1"),
                _project("b-team", "folders/10"),
                _project("old", "folders/10", DELETE_REQUESTED),
                _project("a-nested", "folders/11"),
                _project("other-org", "organizations/2"),
            ]
        )
        folders = _Folders(
            {"folders/10": "organizations/1", "folders/11": "folders/10", "folders/20": "organizations/2"}
        )

        # when
        refs = ResourceManagerProjectDirectory(projects, folders).list_projects("organizations/1")

        # then
        assert [ref.project_id for ref in refs] == ["a-nested", "b-team", "z-root"]

    def test_given_folder_parent_when_listing_then_returns_only_its_subtree(self) -> None:
        # given
        projects = _Projects([_project("z-root", "organizations/1"), _project("a-nested", "folders/11")])
        folders = _Folders({"folders/10": "organizations/1", "folders/11": "folders/10"})

        # when
        refs = ResourceManagerProjectDirectory(projects, folders).list_projects("folders/10")

        # then
        assert [ref.project_id for ref in refs] == ["a-nested"]

    def test_given_missing_role_when_listing_then_raises_source_unavailable_naming_it(self) -> None:
        # given
        directory = ResourceManagerProjectDirectory(_Projects([], PermissionDenied("denied")), _Folders({}))

        # when / then
        with pytest.raises(SourceUnavailableError, match="roles/browser"):
            directory.list_projects("organizations/1")


class TestAncestors:
    def test_given_a_project_in_nested_folders_when_reading_then_returns_them_closest_first(self) -> None:
        # given
        projects = _Projects([_project("api", "folders/11")])
        folders = _Folders({"folders/10": "organizations/1", "folders/11": "folders/10"})

        # when
        ancestors = ResourceManagerProjectDirectory(projects, folders).ancestors("api")

        # then
        assert ancestors == ["folders/11", "folders/10", "organizations/1"]

    def test_given_missing_role_when_reading_then_raises_source_unavailable(self) -> None:
        directory = ResourceManagerProjectDirectory(_Projects([], PermissionDenied("denied")), _Folders({}))

        with pytest.raises(SourceUnavailableError, match="resourcemanager"):
            directory.ancestors("api")
