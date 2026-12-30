"""In-memory fakes of orbee.ports: structural (Protocol) matches, no inheritance needed."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from orbee.core.access import AccessFilter, Binding
from orbee.core.bigquery_costs import RegionUsage, Usage
from orbee.core.changes import NO_FILTER, ChangeEvent, ChangeFilter
from orbee.core.coverage import ProjectRef
from orbee.core.effective_access import AccessAnalysis
from orbee.core.errors import SourceUnavailableError
from orbee.core.failures import (
    CLOUD_RUN,
    COMPOSER,
    Failure,
    FailureRead,
    TaskRef,
    UnreachableProject,
    cloud_run_kind,
    composer_kind,
)
from orbee.core.permissions import Target
from orbee.core.requests import MetricPoint, ServerErrorCount, ServerErrorRead, ServiceMetrics
from orbee.core.scope import Scope
from orbee.core.waste import Inventory, Recommendation, RecommenderCall

NOW = datetime(2026, 10, 24, 8, 0, tzinfo=UTC)


class FakeAuditEventSource:
    description = "fake audit source"

    def __init__(self, events: list[ChangeEvent] | None = None, unavailable: bool = False) -> None:
        self._events = events or []
        self._unavailable = unavailable
        self.read_scopes: list[Scope] = []

    def list_changes(
        self, scope: Scope, limit: int, containers: Sequence[str] = (), match: ChangeFilter = NO_FILTER
    ) -> list[ChangeEvent]:
        if self._unavailable:
            raise SourceUnavailableError("fake source is down")
        self.read_scopes.append(scope)
        matching = [
            event
            for event in self._events
            if scope.since <= event.timestamp < scope.until
            and (not scope.projects or event.project_id in scope.projects or event.container in containers)
            and match.matches(event)
        ]
        return sorted(matching, key=lambda event: event.timestamp, reverse=True)[:limit]

    def last_change_per_project(self, scope: Scope) -> dict[str, datetime]:
        if self._unavailable:
            raise SourceUnavailableError("fake source is down")
        latest: dict[str, datetime] = {}
        for event in self._events:
            if event.project_id and scope.since <= event.timestamp < scope.until:
                latest[event.project_id] = max(latest.get(event.project_id, event.timestamp), event.timestamp)
        return latest


class FakeProjectDirectory:
    description = "fake directory"

    def __init__(self, projects: list[str] | None = None, unavailable: bool = False) -> None:
        self._projects = projects or []
        self._unavailable = unavailable

    def ancestors(self, project: str) -> list[str]:
        if self._unavailable:
            raise SourceUnavailableError(f"cannot read the folders above {project}")
        return ["folders/22", "organizations/123456789012"]

    def list_projects(self, parent: str) -> list[ProjectRef]:
        if self._unavailable:
            raise SourceUnavailableError(f"cannot list the projects under {parent}")
        return [ProjectRef(project_id=project, display_name=project.title()) for project in self._projects]


def make_event(minutes_ago: int, project: str = "solis-dev", now: datetime = NOW) -> ChangeEvent:
    return ChangeEvent(
        timestamp=now - timedelta(minutes=minutes_ago),
        container=f"projects/{project}",
        service="run.googleapis.com",
        method="google.cloud.run.v2.Services.UpdateService",
        resource_name=f"projects/{project}/locations/europe-west1/services/api",
        actor="alice@example.com",
        log_entry_id=f"entry-{project}-{minutes_ago}",
    )


class FakeFailureSource:
    """Reads every project in one call, like the batched adapter; cuts a project past `limit` entries."""

    description = "fake failure source"

    def __init__(self, failures: list[Failure] | None = None, unreachable: frozenset[str] = frozenset()) -> None:
        self._failures = failures or []
        self._unreachable = unreachable
        self.calls: list[list[str]] = []

    def unreadable(self, projects: Sequence[str]) -> dict[str, str]:
        return {project: f"no access to the logs of {project}" for project in projects if project in self._unreachable}

    def read_failures(
        self,
        projects: Sequence[str],
        since: datetime,
        until: datetime,
        limit: int,
        workload: str | None = None,
        service: str | None = None,
    ) -> FailureRead:
        self.calls.append(list(projects))
        unreachable = self.unreadable(projects)
        kept: list[Failure] = []
        truncated: list[str] = []
        for project in projects:
            if project in unreachable:
                continue
            matching = sorted(
                (
                    f
                    for f in self._failures
                    if f.project_id == project
                    and since <= f.timestamp < until
                    and (workload is None or workload.lower() in f.workload.lower())
                    and (service is None or f.service == service)
                ),
                key=lambda failure: failure.timestamp,
                reverse=True,
            )
            if len(matching) > limit:
                truncated.append(project)
            kept += matching[:limit]
        return FailureRead(
            failures=tuple(kept),
            unreachable=tuple(UnreachableProject(project, reason) for project, reason in sorted(unreachable.items())),
            truncated_projects=tuple(truncated),
        )

    def earliest_failure(
        self, project: str, since: datetime, until: datetime, workload: str | None = None
    ) -> datetime | None:
        if project in self._unreachable:
            raise SourceUnavailableError(f"no access to the logs of {project}")
        times = [
            f.timestamp
            for f in self._failures
            if f.project_id == project
            and since <= f.timestamp < until
            and (workload is None or workload.lower() in f.workload.lower())
        ]
        return min(times, default=None)


class FakeRequestMetrics:
    """Counts already summed per project, service and status; records the windows it was asked for."""

    description = "fake metrics"

    def __init__(
        self,
        counts: list[ServerErrorCount] | None = None,
        unreachable: frozenset[str] = frozenset(),
        unavailable: bool = False,
        points: dict[str, list[MetricPoint]] | None = None,
    ) -> None:
        self._counts = counts or []
        self._unreachable = unreachable
        self._unavailable = unavailable
        self._points = points or {}
        self.windows: list[tuple[datetime, datetime]] = []
        self.around_calls: list[tuple[str, str, datetime, datetime, timedelta]] = []

    def around(self, project: str, service: str, since: datetime, until: datetime, step: timedelta) -> ServiceMetrics:
        if self._unavailable or project in self._unreachable:
            raise SourceUnavailableError(f"cannot read the metrics of {project}")
        self.around_calls.append((project, service, since, until, step))
        kept = tuple(point for point in self._points.get(service, []) if since < point.at <= until)
        return ServiceMetrics(project, service, since, until, step, kept)

    def server_errors(self, projects: Sequence[str], since: datetime, until: datetime) -> ServerErrorRead:
        if self._unavailable:
            raise SourceUnavailableError("fake metrics are down")
        self.windows.append((since, until))
        return ServerErrorRead(
            counts=tuple(c for c in self._counts if c.project_id in projects and c.project_id not in self._unreachable),
            unreachable=tuple(
                UnreachableProject(project, "no monitoring.timeSeries.list")
                for project in projects
                if project in self._unreachable
            ),
        )


def make_count(project: str = "solis-dev", service: str = "api", status: int = 503, count: int = 1200):
    return ServerErrorCount(project, service, "europe-west1", status, count)


DEFAULT_TASK = TaskRef(dag_id="sales_daily", task_id="load_orders", run="scheduled__2026-10-24", try_number=1)


def make_failure(
    minutes_ago: int,
    project: str = "solis-dev",
    *,
    task: TaskRef | None = DEFAULT_TASK,
    source_log: str = "airflow-worker",
    message: str = "Task failed with exception\nTraceback (most recent call last):\n  ...",
    now: datetime = NOW,
) -> Failure:
    return Failure(
        timestamp=now - timedelta(minutes=minutes_ago),
        project_id=project,
        service=COMPOSER,
        workload="composer-dev",
        location="europe-west1",
        source_log=source_log,
        kind=composer_kind(task, source_log, message),
        message=message,
        log_entry_id=f"failure-{project}-{minutes_ago}",
        task=task,
    )


def make_run_failure(
    minutes_ago: int,
    project: str = "solis-dev",
    *,
    source_log: str = "run.googleapis.com/requests",
    http_status: int | None = 503,
    execution: str | None = None,
    workload: str = "api",
    message: str = "HTTP 503 GET /orders",
    now: datetime = NOW,
) -> Failure:
    return Failure(
        timestamp=now - timedelta(minutes=minutes_ago),
        project_id=project,
        service=CLOUD_RUN,
        workload=workload,
        location="europe-west1",
        source_log=source_log,
        kind=cloud_run_kind(source_log, execution),
        message=message,
        log_entry_id=f"run-{project}-{minutes_ago}",
        execution=execution,
        http_status=http_status,
    )


class FakePermissionChecker:
    description = "fake permission checker"

    def __init__(self, held: dict[str, list[str]] | None = None, errors: dict[str, str] | None = None) -> None:
        self._held = held or {}
        self._errors = errors or {}

    def held(self, target: Target, resource: str, permissions: Sequence[str]) -> list[str]:
        if resource in self._errors:
            raise SourceUnavailableError(self._errors[resource])
        return [permission for permission in permissions if permission in self._held.get(resource, [])]


class FakeIamPolicySource:
    description = "fake IAM policy source"

    def __init__(
        self, bindings: list[Binding] | None = None, domains: frozenset[str] = frozenset(), unavailable: bool = False
    ) -> None:
        self._bindings = bindings or []
        self._domains = domains
        self._unavailable = unavailable

    def search_bindings(self, parent: str, match: AccessFilter, limit: int) -> list[Binding]:
        if self._unavailable:
            raise SourceUnavailableError("fake IAM source is down")
        return [binding for binding in self._bindings if match.matches(binding)][:limit]

    def internal_domains(self, parent: str) -> frozenset[str]:
        return self._domains


class FakeAccessAnalyzer:
    description = "fake access analyzer"

    def __init__(self, analysis: AccessAnalysis | None = None, error: str | None = None) -> None:
        self._analysis = analysis or AccessAnalysis(paths=(), fully_explored=True)
        self._error = error
        self.queries: list[tuple[str, str, str, tuple[str, ...]]] = []

    def analyze(self, scope: str, principal: str, resource: str, permissions: Sequence[str]) -> AccessAnalysis:
        self.queries.append((scope, principal, resource, tuple(permissions)))
        if self._error:
            raise SourceUnavailableError(self._error)
        return self._analysis


def make_binding(member: str, role: str = "roles/viewer", project: str | None = "solis-dev") -> Binding:
    resource = (
        f"//cloudresourcemanager.googleapis.com/projects/{project}"
        if project
        else "//cloudresourcemanager.googleapis.com/organizations/123456789012"
    )
    return Binding(
        resource=resource,
        asset_type="cloudresourcemanager.googleapis.com/Project"
        if project
        else "cloudresourcemanager.googleapis.com/Organization",
        project_id=project,
        role=role,
        member=member,
    )


class FakeSharedVpcSource:
    description = "fake shared vpc"

    def __init__(self, host: str | None = None, error: str | None = None) -> None:
        self._host = host
        self._error = error
        self.asked: list[str] = []

    def host_project(self, project: str) -> str | None:
        self.asked.append(project)
        if self._error:
            raise SourceUnavailableError(self._error)
        return self._host


def make_region_usage(region: str, projects: dict[str, int] | None = None, jobs: tuple = ()) -> RegionUsage:
    """`projects` maps a project to its bytes billed, one job and no slot time each."""
    usages = tuple(Usage(name, 1, billed, 0) for name, billed in (projects or {}).items())
    total = Usage("total", len(usages), sum(usage.bytes_billed for usage in usages), 0)
    return RegionUsage(region, total, usages, (), tuple(jobs))


class FakeBigQueryJobsSource:
    description = "fake bigquery jobs"

    def __init__(self, regions: dict[str, RegionUsage | str] | None = None) -> None:
        """`regions` maps a region to its usage, or to the error it raises; missing means no job."""
        self._regions = regions or {}
        self.reads: list[tuple[str, int | None, int]] = []

    def usage(self, region: str, since: datetime, until: datetime, folder: int | None, top: int) -> RegionUsage:
        self.reads.append((region, folder, top))
        found = self._regions.get(region, make_region_usage(region))
        if isinstance(found, str):
            raise SourceUnavailableError(found)
        return found


class FakeDatasetLocations:
    description = "fake dataset locations"

    def __init__(self, locations: list[str] | None = None, error: str | None = None) -> None:
        self._locations = locations or []
        self._error = error

    def locations(self, parent: str) -> list[str]:
        if self._error:
            raise SourceUnavailableError(self._error)
        return self._locations


class FakeResourceInventory:
    description = "fake inventory"

    def __init__(self, inventory: Inventory | None = None, error: str | None = None) -> None:
        self._inventory = inventory or Inventory((), {}, None)
        self._error = error
        self.asked: list[tuple[str, list[str]]] = []

    def inventory(self, parent: str, asset_types) -> Inventory:
        self.asked.append((parent, list(asset_types)))
        if self._error:
            raise SourceUnavailableError(self._error)
        return self._inventory


class FakeRecommendationSource:
    description = "fake recommender"

    def __init__(
        self,
        by_call: dict[str, list[Recommendation] | str] | None = None,
        unattended: list[Recommendation] | str | None = None,
    ) -> None:
        """`by_call` maps a call's parent to its recommendations, or to the error it raises."""
        self._by_call = by_call or {}
        self._unattended = unattended or []
        self.calls: list[str] = []

    def recommendations(self, target: RecommenderCall) -> list[Recommendation]:
        self.calls.append(target.parent)
        found = self._by_call.get(target.parent, [])
        if isinstance(found, str):
            raise SourceUnavailableError(found)
        return found

    def unattended_projects(self, organization: str) -> list[Recommendation]:
        self.calls.append(f"{organization}/unattended")
        if isinstance(self._unattended, str):
            raise SourceUnavailableError(self._unattended)
        return self._unattended
