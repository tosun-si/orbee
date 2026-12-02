"""The projects of an organization or folder, from Resource Manager: nested folders included.

Two searches (every visible folder, every visible project) and the folder tree rebuilt locally:
seconds for an organization, where walking it folder by folder takes one call per folder.
"""

from __future__ import annotations

from collections import defaultdict

from google.api_core.exceptions import Forbidden, GoogleAPICallError, NotFound
from google.cloud import resourcemanager_v3

from orbee.adapters._errors import reason
from orbee.core.coverage import ProjectRef
from orbee.core.errors import SourceUnavailableError

_ACTIVE_PROJECT = resourcemanager_v3.Project.State.ACTIVE
_ACTIVE_FOLDER = resourcemanager_v3.Folder.State.ACTIVE


class ResourceManagerProjectDirectory:
    def __init__(self, projects: resourcemanager_v3.ProjectsClient, folders: resourcemanager_v3.FoldersClient) -> None:
        self._projects = projects
        self._folders = folders

    @property
    def description(self) -> str:
        return "Resource Manager (active projects, nested folders included)"

    def list_projects(self, parent: str) -> list[ProjectRef]:
        try:
            under = self._subtree(parent)
            refs = [
                ProjectRef(project_id=project.project_id, display_name=project.display_name)
                for project in self._projects.search_projects(query="")
                if project.parent in under and project.state == _ACTIVE_PROJECT
            ]
        except Forbidden as exc:
            raise SourceUnavailableError(
                f"cannot list the projects under {parent}: you need roles/browser on it"
            ) from exc
        except NotFound as exc:
            raise SourceUnavailableError(f"{parent} not found") from exc
        except GoogleAPICallError as exc:
            raise SourceUnavailableError(f"listing the projects under {parent} failed: {reason(exc)}") from exc
        return sorted(refs, key=lambda ref: ref.project_id)

    def ancestors(self, project: str) -> list[str]:
        """`folders/2`, `folders/1`, `organizations/3`: one get per level, a few levels in practice."""
        chain: list[str] = []
        try:
            parent = self._projects.get_project(name=f"projects/{project}").parent
            while parent:
                chain.append(parent)
                if not parent.startswith("folders/"):
                    break
                parent = self._folders.get_folder(name=parent).parent
        except Forbidden as exc:
            raise SourceUnavailableError(
                f"cannot read the folders above {project}: you need resourcemanager.projects.get and "
                "resourcemanager.folders.get"
            ) from exc
        except NotFound as exc:
            raise SourceUnavailableError(f"project {project} not found") from exc
        except GoogleAPICallError as exc:
            raise SourceUnavailableError(f"reading the folders above {project} failed: {reason(exc)}") from exc
        return chain

    def _subtree(self, parent: str) -> set[str]:
        """`parent` and every active folder below it."""
        children: dict[str, list[str]] = defaultdict(list)
        for folder in self._folders.search_folders(query=""):
            if folder.state == _ACTIVE_FOLDER:
                children[folder.parent].append(folder.name)
        under, stack = {parent}, [parent]
        while stack:
            for child in children[stack.pop()]:
                if child not in under:
                    under.add(child)
                    stack.append(child)
        return under
