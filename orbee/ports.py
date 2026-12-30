"""Outbound ports: what the operations need from the outside world. Adapters live in orbee.adapters."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Protocol

from orbee.core.access import AccessFilter, Binding
from orbee.core.bigquery_costs import RegionUsage
from orbee.core.changes import NO_FILTER, ChangeEvent, ChangeFilter
from orbee.core.coverage import ProjectRef
from orbee.core.effective_access import AccessAnalysis
from orbee.core.failures import FailureRead
from orbee.core.permissions import Target
from orbee.core.requests import ServerErrorRead, ServiceMetrics
from orbee.core.scope import Scope
from orbee.core.waste import Inventory, Recommendation, RecommenderCall


class AuditEventSource(Protocol):
    """Reads the changes made to the platform. Read-only."""

    @property
    def description(self) -> str:
        """Where the events come from, shown with every answer (e.g. `BigQuery my-project.orbee_audit`)."""
        ...

    def list_changes(
        self, scope: Scope, limit: int, containers: Sequence[str] = (), match: ChangeFilter = NO_FILTER
    ) -> list[ChangeEvent]:
        """At most `limit` changes in the scope matching `match`, most recent first. Raises SourceUnavailableError.

        The filter is applied at the source, before the limit: a narrow question reads far back.

        `containers` (`organizations/1`, `folders/2`) add the changes made on them, such as an
        organization IAM binding; a source that covers the whole parent already has them.
        """
        ...

    def last_change_per_project(self, scope: Scope) -> dict[str, datetime]:
        """Time of the latest change of each project with one in the window. Raises SourceUnavailableError.

        A source that covers the whole parent answers for every project it holds; a source read
        project by project answers for `scope.projects`.
        """
        ...


class FailureSource(Protocol):
    """Reads the error entries workloads write to their logs. Read-only."""

    @property
    def description(self) -> str:
        """Where the failures come from, shown with every answer."""
        ...

    def read_failures(
        self,
        projects: Sequence[str],
        since: datetime,
        until: datetime,
        limit: int,
        workload: str | None = None,
        service: str | None = None,
    ) -> FailureRead:
        """Error entries of `projects` in [since, until), at most `limit` per project that is cut.

        `workload` keeps, at the source and before the limit, the entries of the services, jobs,
        environments or principals whose name contains it; `service`, those of one product
        (`cloud_run`, `bigquery`, `composer`, `vpc_sc`).

        A project that cannot be read is in `unreachable`, with the reason, never left out
        silently. Raises SourceUnavailableError when the source itself cannot be reached.
        """
        ...

    def unreadable(self, projects: Sequence[str]) -> dict[str, str]:
        """The projects whose logs cannot be read, each with the reason. Empty when all can be read."""
        ...

    def earliest_failure(
        self, project: str, since: datetime, until: datetime, workload: str | None = None
    ) -> datetime | None:
        """The time of the oldest error entry of `project` in [since, until), None when there is none.

        Raises SourceUnavailableError when it cannot be read.
        """
        ...


class RequestMetrics(Protocol):
    """Counts the requests workloads answered with a server error, from the platform's metrics. Read-only."""

    @property
    def description(self) -> str:
        """Where the counts come from, shown with every answer."""
        ...

    def server_errors(self, projects: Sequence[str], since: datetime, until: datetime) -> ServerErrorRead:
        """The 5xx answered in [since, until), per project, service, location and status.

        A project whose metrics cannot be read is in `unreachable`, with the reason. Raises
        SourceUnavailableError when the source itself cannot be reached.
        """
        ...

    def around(self, project: str, service: str, since: datetime, until: datetime, step: timedelta) -> ServiceMetrics:
        """The requests, 5xx, p95 latency and instances of one service in [since, until), per `step`.

        Raises SourceUnavailableError when its metrics cannot be read.
        """
        ...


class ProjectDirectory(Protocol):
    """Lists the projects of an organization or folder. Read-only."""

    @property
    def description(self) -> str:
        """Where the project list comes from, shown with every answer."""
        ...

    def list_projects(self, parent: str) -> list[ProjectRef]:
        """Active projects under `parent` (`organizations/1`, `folders/2`), nested folders included.

        Raises SourceUnavailableError when the parent cannot be browsed.
        """
        ...

    def ancestors(self, project: str) -> list[str]:
        """The folders and organization above `project`, closest first. Raises SourceUnavailableError."""
        ...


class SharedVpcSource(Protocol):
    """Where a project's network lives: the Shared VPC host it is attached to."""

    @property
    def description(self) -> str:
        """Where the answer comes from, stated with it."""
        ...

    def host_project(self, project: str) -> str | None:
        """The host project of `project`, None when it is not a Shared VPC service project;
        raises SourceUnavailableError when it cannot be read."""
        ...


class PermissionChecker(Protocol):
    """Tells which permissions the caller holds on a resource (testIamPermissions). Read-only."""

    @property
    def description(self) -> str:
        """How the permissions are checked, shown with every answer."""
        ...

    def held(self, target: Target, resource: str, permissions: Sequence[str]) -> list[str]:
        """The subset of `permissions` the caller holds on `resource`.

        `resource` is `organizations/1`, `folders/2` or `projects/p` for Resource Manager
        targets, `project.dataset.table` for the audit table. Raises SourceUnavailableError when
        the resource does not exist or the check fails.
        """
        ...


class IamPolicySource(Protocol):
    """Reads the IAM policies of an organization or folder and everything below it. Read-only."""

    @property
    def description(self) -> str:
        """Where the bindings come from, shown with every answer."""
        ...

    def search_bindings(self, parent: str, match: AccessFilter, limit: int) -> list[Binding]:
        """At most `limit` bindings under `parent` matching `match`. Raises SourceUnavailableError."""
        ...

    def internal_domains(self, parent: str) -> frozenset[str]:
        """The domains of the organization above `parent`; empty when they cannot be read."""
        ...


class AccessAnalyzer(Protocol):
    """Finds the paths that give a principal access to a resource, groups and parents expanded. Read-only."""

    @property
    def description(self) -> str:
        """Where the analysis comes from, shown with every answer."""
        ...

    def analyze(self, scope: str, principal: str, resource: str, permissions: Sequence[str]) -> AccessAnalysis:
        """The allow-policy bindings under `scope` that give `principal` a role, or one of `permissions`, on
        `resource`, directly, through a group or from a parent. One call is one analysis: the source can be
        rate-limited per day. Raises SourceUnavailableError when it cannot answer, the quota included.
        """
        ...


class BigQueryJobsSource(Protocol):
    """The query jobs of the organization, one region at a time."""

    @property
    def description(self) -> str:
        """Where the answer comes from, stated with it."""
        ...

    def usage(self, region: str, since: datetime, until: datetime, folder: int | None, top: int) -> RegionUsage:
        """The jobs, bytes billed and slot time per project and principal, and the `top` costliest jobs;
        only the jobs under `folder` when given."""
        ...


class DatasetLocations(Protocol):
    """Where the organization keeps BigQuery data: the regions worth reading."""

    @property
    def description(self) -> str:
        """Where the answer comes from, stated with it."""
        ...

    def locations(self, parent: str) -> list[str]:
        """The locations of the BigQuery datasets under `parent`: `EU`, `europe-west1`..."""
        ...


class ResourceInventory(Protocol):
    """The resources under the parent that the recommenders look at, and the projects they belong to."""

    @property
    def description(self) -> str:
        """Where the answer comes from, stated with it."""
        ...

    def inventory(self, parent: str, asset_types: Sequence[str]) -> Inventory:
        """The resources of `asset_types` under `parent`, with their project and location, the active
        projects and the organization. Raises SourceUnavailableError."""
        ...


class RecommendationSource(Protocol):
    """Google's recommendations, read in place. Read-only: never applied, claimed or dismissed."""

    @property
    def description(self) -> str:
        """Where the answer comes from, stated with it."""
        ...

    def recommendations(self, target: RecommenderCall) -> list[Recommendation]:
        """The open recommendations of one recommender in one project and location.

        Raises SourceUnavailableError (permission, quota).
        """
        ...

    def unattended_projects(self, organization: str) -> list[Recommendation]:
        """The open unattended-project recommendations of every project in `organization`, in one call.

        Raises SourceUnavailableError.
        """
        ...
