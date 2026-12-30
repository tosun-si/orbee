"""Operations shared by the CLI, the MCP server (later) and the SaaS.

Each function takes the ports it needs as keyword arguments; orbee.wiring binds them to the
GCP adapters. Rules stay in orbee.core, reads go through the ports.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from operator import attrgetter

from orbee.core import waste as waste_rules
from orbee.core.access import AccessFilter, AccessReport, Grant, risks
from orbee.core.bigquery_costs import DEFAULT_REGIONS, BigQueryCostReport, RegionUsage, merge, region_of
from orbee.core.brief import Brief, Ownership, build_brief
from orbee.core.changes import NO_FILTER, ChangeFilter, ChangesReport
from orbee.core.coverage import CoverageReport, build_coverage
from orbee.core.effective_access import AccessCheck, parse_principal, parse_resource
from orbee.core.errors import InvalidScopeError, SourceUnavailableError
from orbee.core.failures import (
    CLOUD_RUN,
    NO_FAILURE_FILTER,
    Failure,
    FailureFilter,
    FailureKind,
    FailuresReport,
    UnreachableProject,
    group_failures,
)
from orbee.core.incident import (
    AFTER_START,
    MAX_EPISODES,
    MAX_READS_BACK,
    IncidentReport,
    metric_services,
    pick_episode,
    rank_leads,
    split_episodes,
)
from orbee.core.permissions import REQUIREMENTS, Check, DoctorReport, Target, evaluate
from orbee.core.requests import ServerErrors, ServiceMetrics, counted_since, keep, step_for
from orbee.core.scope import Scope
from orbee.ports import (
    AccessAnalyzer,
    AuditEventSource,
    BigQueryJobsSource,
    DatasetLocations,
    FailureSource,
    IamPolicySource,
    PermissionChecker,
    ProjectDirectory,
    RecommendationSource,
    RequestMetrics,
    ResourceInventory,
    SharedVpcSource,
)


def list_changes(
    since: datetime,
    projects: Iterable[str] = (),
    limit: int = 200,
    *,
    source: AuditEventSource,
    clock: Callable[[], datetime],
    directory: ProjectDirectory | None = None,
    parent: str | None = None,
    logs: FailureSource | None = None,
    match: ChangeFilter = NO_FILTER,
    until: datetime | None = None,
    containers: Iterable[str] = (),
) -> ChangesReport:
    """What changed on the platform from `since` until now, most recent first.

    Without `projects` and with a `directory`, reads every active project under `parent` and the
    parent itself: for a source read project by project. Without a directory, an empty scope is
    every project the source covers. With `logs`, projects whose logs cannot be read are
    reported as unreachable, never as quiet, and the operation fails when none can be read.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")
    named = frozenset(projects)
    discovered_under = None
    if not named and directory is not None and parent is not None:
        named = frozenset(ref.project_id for ref in directory.list_projects(parent))
        if not named:
            raise InvalidScopeError(f"no active project found under {parent}")
        discovered_under = parent
    unreachable = logs.unreadable(sorted(named)) if logs is not None and named else {}
    if named and len(unreachable) == len(named):
        raise SourceUnavailableError("; ".join(f"{project}: {why}" for project, why in sorted(unreachable.items())))
    collected_at = clock()
    # A window may end before now: the changes just before a failure, not the week since.
    end = min(until, collected_at) if until is not None else collected_at
    scope = Scope(since=since, until=end, projects=named - unreachable.keys())
    # One extra row tells a complete answer from a cut one.
    read_in = ([discovered_under] if discovered_under else []) + [
        item for item in containers if item != discovered_under
    ]
    found = source.list_changes(scope, limit=limit + 1, containers=read_in, match=match)
    events = sorted(found, key=attrgetter("timestamp"), reverse=True)
    return ChangesReport(
        source=source.description,
        scope=Scope(since=since, until=end, projects=named),
        collected_at=collected_at,
        changes=tuple(events[:limit]),
        truncated=len(events) > limit,
        unreachable=tuple(UnreachableProject(project, why) for project, why in sorted(unreachable.items())),
        discovered_under=discovered_under,
        match=match,
    )


def list_failures(
    since: datetime,
    projects: Iterable[str] = (),
    limit: int = 500,
    *,
    source: FailureSource,
    clock: Callable[[], datetime],
    directory: ProjectDirectory | None = None,
    parent: str | None = None,
    match: FailureFilter = NO_FAILURE_FILTER,
    metrics: RequestMetrics | None = None,
) -> FailuresReport:
    """What failed in the projects from `since` until now, grouped per task run, job execution or error.

    Without `projects`, reads every active project under `parent`, listed by `directory`. Logs
    are read at the source: a project that cannot be read is reported as unreachable, never as
    healthy, and the operation fails when none can be read. `limit` bounds the error entries
    kept for a project that has more: it is then reported as truncated.

    With `metrics`, the 5xx of the Cloud Run services are also counted from their metrics, in
    parallel: exact even where the logs are cut. A project whose metrics cannot be read is
    reported with them; it never fails the answer.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")
    named = frozenset(projects)
    discovered_under = None
    if not named:
        if directory is None or parent is None:
            raise InvalidScopeError("name at least one project, or set ORBEE_PARENT to read every project under it")
        named = frozenset(ref.project_id for ref in directory.list_projects(parent))
        if not named:
            raise InvalidScopeError(f"no active project found under {parent}")
        discovered_under = parent
    if metrics is None or match.service not in (None, CLOUD_RUN) or match.kind not in (None, FailureKind.REQUEST):
        report, _ = _read_failures(since, named, limit, source, clock, match, discovered_under)
        return report
    collected_at = clock()
    with ThreadPoolExecutor(max_workers=1) as pool:
        counted = pool.submit(_server_errors, metrics, named, since, collected_at, match.workload)
        report, _ = _read_failures(since, named, limit, source, lambda: collected_at, match, discovered_under)
        return replace(report, server_errors=counted.result())


def _server_errors(
    metrics: RequestMetrics, projects: Iterable[str], since: datetime, until: datetime, workload: str | None
) -> ServerErrors:
    start = counted_since(since, until)
    try:
        read = metrics.server_errors(sorted(projects), start, until)
    except SourceUnavailableError as exc:
        unreachable = tuple(UnreachableProject(project, str(exc)) for project in sorted(projects))
        return ServerErrors(metrics.description, start, until, (), unreachable)
    return ServerErrors(metrics.description, start, until, keep(read.counts, workload), read.unreachable)


def _read_failures(
    since: datetime,
    projects: frozenset[str],
    limit: int,
    source: FailureSource,
    clock: Callable[[], datetime],
    match: FailureFilter,
    discovered_under: str | None = None,
) -> tuple[FailuresReport, tuple[Failure, ...]]:
    """The report and the matching entries themselves, for the operations that need their exact times."""
    collected_at = clock()
    scope = Scope(since=since, until=collected_at, projects=projects)
    # The workload and product filters go to the source: applied after the limit, a busy project hides them.
    read = source.read_failures(sorted(scope.projects), scope.since, scope.until, limit, match.workload, match.service)
    if len(read.unreachable) == len(scope.projects):
        raise SourceUnavailableError("; ".join(f"{item.project_id}: {item.reason}" for item in read.unreachable))
    entries = tuple(failure for failure in read.failures if match.matches(failure))
    report = FailuresReport(
        source=source.description,
        scope=scope,
        collected_at=collected_at,
        groups=group_failures(entries),
        unreachable=read.unreachable,
        truncated_projects=read.truncated_projects,
        discovered_under=discovered_under,
        match=match,
    )
    return report, entries


def coverage(
    parent: str,
    since: datetime,
    *,
    directory: ProjectDirectory,
    audit: AuditEventSource,
    logs: FailureSource,
    clock: Callable[[], datetime],
) -> CoverageReport:
    """Which projects under `parent` Orbee sees: listed or not, last change in the window, logs readable or not.

    The directory must answer: without it there is no list to report on. An unreadable audit
    source is reported in the answer (last changes unknown), and so is each project whose logs
    cannot be read: coverage is the diagnostic, it shows the gaps instead of failing on them.
    """
    collected_at = clock()
    listed = directory.list_projects(parent)
    listed_ids = {ref.project_id for ref in listed}
    logs_errors = logs.unreadable(sorted(listed_ids))
    window = Scope(since=since, until=collected_at)
    audit_error = None
    try:
        # A source read project by project answers for the readable listed ones; a source that
        # covers the whole parent also returns the projects missing from the list.
        last_changes = audit.last_change_per_project(
            Scope(since=since, until=collected_at, projects=frozenset(listed_ids - logs_errors.keys()))
        )
    except SourceUnavailableError as exc:
        last_changes, audit_error = {}, str(exc)
    if unlisted := sorted(last_changes.keys() - listed_ids):
        logs_errors |= logs.unreadable(unlisted)
    return CoverageReport(
        parent=parent,
        sources=(directory.description, audit.description, logs.description),
        scope=window,
        collected_at=collected_at,
        projects=build_coverage(listed, last_changes, logs_errors),
        audit_error=audit_error,
    )


def doctor(
    *,
    parent: str | None,
    projects: Iterable[str],
    host_project: str | None,
    audit_table: str | None,
    checker: PermissionChecker,
    clock: Callable[[], datetime],
) -> DoctorReport:
    """Which permissions the caller misses for each source Orbee is configured to read.

    Checks the parent (or each named project when there is no parent), the project hosting the
    audit dataset and the audit table. A check that cannot run is reported as unknown, with its
    reason, never as passed.
    """
    targets: list[tuple[Target, str]] = []
    if parent:
        targets.append((Target.PARENT, parent))
    targets += [(Target.PROJECT, f"projects/{project}") for project in sorted(set(projects))]
    if host_project:
        targets.append((Target.HOST_PROJECT, f"projects/{host_project}"))
    if audit_table:
        targets.append((Target.AUDIT_TABLE, audit_table))
    if not targets:
        raise InvalidScopeError("nothing to check: set ORBEE_PARENT or name a project")

    checks = []
    for target, resource in targets:
        requirement = REQUIREMENTS[target]
        try:
            held = checker.held(target, resource, requirement.permissions)
        except SourceUnavailableError as exc:
            checks.append(Check(requirement, resource, error=str(exc)))
            continue
        checks.append(evaluate(requirement, resource, held))
    return DoctorReport(source=checker.description, collected_at=clock(), checks=tuple(checks))


def list_access(
    parent: str,
    match: AccessFilter,
    limit: int = 5000,
    risky_only: bool = False,
    *,
    source: IamPolicySource,
    clock: Callable[[], datetime],
    internal_domains: Iterable[str] = (),
) -> AccessReport:
    """Who holds which role on what, under `parent`: organization, folders, projects, resources.

    Each binding carries its risks (public, basic role to a person, external member). External
    is assessed against `internal_domains`, or the organization's domain when none is given.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")
    collected_at = clock()
    # One extra binding tells a complete answer from a cut one.
    bindings = source.search_bindings(parent, match, limit + 1)
    domains = frozenset(domain.lower() for domain in internal_domains) or source.internal_domains(parent)
    grants = [Grant(binding, risks(binding, domains)) for binding in bindings[:limit]]
    if risky_only:
        grants = [grant for grant in grants if grant.risks]
    return AccessReport(
        source=source.description,
        parent=parent,
        collected_at=collected_at,
        grants=tuple(grants),
        truncated=len(bindings) > limit,
        match=match,
        internal_domains=domains,
        risky_only=risky_only,
    )


def check_access(
    scope: str,
    principal: str,
    resource: str,
    permissions: Iterable[str] = (),
    *,
    analyzer: AccessAnalyzer,
    clock: Callable[[], datetime],
) -> AccessCheck:
    """Can `principal` reach `resource`, and through which binding, group and parent.

    `scope` is the organization or folder whose policies count: a binding above it is not seen.
    Without `permissions`, every role the principal holds on the resource; with them, only the
    bindings whose role contains one. One call is one analysis of a rate-limited source.
    """
    wanted = tuple(dict.fromkeys(permission.strip() for permission in permissions if permission.strip()))
    principal, resource = parse_principal(principal), parse_resource(resource)
    collected_at = clock()
    analysis = analyzer.analyze(scope, principal, resource, wanted)
    return AccessCheck(
        source=analyzer.description,
        scope=scope,
        principal=principal,
        resource=resource,
        permissions=wanted,
        collected_at=collected_at,
        analysis=analysis,
    )


def bigquery_costs(
    parent: str,
    since: datetime,
    top: int = 10,
    regions: Iterable[str] = (),
    *,
    jobs: BigQueryJobsSource,
    locations: DatasetLocations,
    clock: Callable[[], datetime],
) -> BigQueryCostReport:
    """The projects, principals and query jobs that billed the most since `since`, across the regions.

    Without `regions`, the locations of the organization's datasets plus the US and EU
    multi-regions. A region that cannot be read is reported and leaves the answer partial; when
    none can, the error is raised: an empty answer would read as "BigQuery costs nothing".
    """
    if top < 1:
        raise ValueError("top must be at least 1")
    until = clock()
    if since >= until:
        raise InvalidScopeError("since must be in the past")
    folder = _folder_number(parent)
    named = tuple(dict.fromkeys(region_of(region) for region in regions))
    regions_error = None
    if named:
        chosen, regions_from = named, "named by the caller"
    else:
        try:
            found = [region_of(location) for location in locations.locations(parent)]
        except SourceUnavailableError as exc:
            found, regions_error = [], str(exc)
        chosen = tuple(sorted(dict.fromkeys([*found, *DEFAULT_REGIONS])))
        regions_from = f"dataset locations from {locations.description}, plus the US and EU multi-regions"

    def read(region: str) -> RegionUsage | str:
        try:
            return jobs.usage(region, since, until, folder, top)
        except SourceUnavailableError as exc:
            return f"{region}: {exc}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(read, chosen))
    reads = [result for result in results if isinstance(result, RegionUsage)]
    errors = tuple(result for result in results if isinstance(result, str))
    if not reads:
        raise SourceUnavailableError(errors[0].split(": ", 1)[1] if errors else "no region to read")
    total, projects, principals, top_jobs = merge(reads, top)
    return BigQueryCostReport(
        source=jobs.description,
        scope=parent,
        since=since,
        until=until,
        collected_at=until,
        regions=tuple(read.region for read in reads),
        regions_from=regions_from,
        total=total,
        projects=projects,
        principals=principals,
        jobs=top_jobs,
        region_errors=errors,
        groups_cut=any(read.groups_cut for read in reads),
        regions_error=regions_error,
    )


def waste(
    parent: str,
    max_calls: int = waste_rules.DEFAULT_MAX_CALLS,
    unattended: bool = True,
    *,
    inventory: ResourceInventory,
    source: RecommendationSource,
    clock: Callable[[], datetime],
) -> waste_rules.WasteReport:
    """Google's open recommendations to remove or shrink what runs for nothing under `parent`.

    Asks only where Cloud Asset Inventory finds a resource a recommender looks at, at most
    `max_calls` calls; unattended projects take one call on the organization. A call that fails or
    is left out by the budget is reported and leaves the answer partial; when every call fails,
    the error is raised: an empty answer would read as "nothing to clean up".
    """
    if max_calls < 1:
        raise ValueError("max_calls must be at least 1")
    found = inventory.inventory(parent, list(waste_rules.BY_ASSET_TYPE))
    planned = waste_rules.targets(found.resources)
    budget = max_calls
    recommendations: list[waste_rules.Recommendation] = []
    not_read: list[waste_rules.NotRead] = []
    calls = evaluated = 0

    if unattended and found.organization and found.projects:
        calls, budget = calls + 1, budget - 1
        try:
            listed = source.unattended_projects(found.organization)
        except SourceUnavailableError as exc:
            not_read.append(waste_rules.NotRead(f"{found.organization} ({waste_rules.UNATTENDED.what})", str(exc)))
        else:
            evaluated += 1
            # The organization lists every project: keep those under the parent.
            recommendations += [item for item in listed if item.project in found.projects]

    chosen, left_out = planned[: max(budget, 0)], planned[max(budget, 0) :]

    def read(target: waste_rules.RecommenderCall) -> list[waste_rules.Recommendation] | waste_rules.NotRead:
        try:
            return source.recommendations(target)
        except SourceUnavailableError as exc:
            return waste_rules.NotRead(target.parent, str(exc))

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(read, chosen))
    calls += len(chosen)
    for result in results:
        if isinstance(result, waste_rules.NotRead):
            not_read.append(result)
        else:
            evaluated += 1
            recommendations += result
    if calls and not evaluated:
        raise SourceUnavailableError(f"{not_read[0].target}: {not_read[0].reason}")
    return waste_rules.WasteReport(
        source=f"{source.description}; resources from {inventory.description}",
        scope=parent,
        collected_at=clock(),
        recommendations=waste_rules.ranked(recommendations),
        projects=found.projects,
        resources_found=len(found.resources),
        calls=calls,
        evaluated=evaluated,
        not_read=tuple(not_read),
        over_budget=len(left_out),
    )


def _folder_number(parent: str) -> int | None:
    """JOBS_BY_ORGANIZATION covers the organization: a folder parent keeps the jobs of its projects."""
    if parent.startswith("folders/"):
        return int(parent.removeprefix("folders/"))
    return None


def investigate_incident(
    project: str,
    since: datetime,
    workload: str | None = None,
    lookback: timedelta = timedelta(hours=1),
    at: datetime | None = None,
    *,
    failure_source: FailureSource,
    audit: AuditEventSource,
    clock: Callable[[], datetime],
    iam: IamPolicySource | None = None,
    parent: str | None = None,
    logs: FailureSource | None = None,
    failure_limit: int = 2000,
    change_limit: int = 1000,
    related: Iterable[str] = (),
    directory: ProjectDirectory | None = None,
    metrics: RequestMetrics | None = None,
    network: SharedVpcSource | None = None,
) -> IncidentReport:
    """One incident of `project` (or one workload): its failures, the changes from `lookback` before
    its start to shortly after, and the changes ranked as leads by a stated rule.

    The failures since `since` are split into episodes; the MAX_EPISODES most recent get their leads,
    each from its own read of the changes, and the latest (or the one at `at`) is detailed. Without
    any failure, no change is read: there is no incident to explain. The access to the failing
    workloads is context; when it cannot be read, the reason is reported, not raised.

    With `metrics`, the requests, 5xx, latency and instances of the episode's Cloud Run services
    are read from `lookback` before its start to `lookback` after, in parallel with the changes;
    from the window's first failure when the start is uncertain. Like access, they are context:
    a service whose metrics cannot be read is reported, not raised.

    With `network`, the Shared VPC host of the project is found and its changes read with the
    project's: a firewall or route change there breaks the project without showing in its logs.
    """
    if failure_limit < 1:
        raise ValueError("failure_limit must be at least 1")
    failures, entries = _read_back_to_start(
        project, since, FailureFilter(workload=workload), at, failure_limit, failure_source, clock
    )
    episodes = split_episodes(entries)
    episode = pick_episode(episodes, at)
    earliest_in_window = None
    if failures.truncated_projects and episodes and episode is episodes[0]:
        # Still cut: one more read, oldest first, bounds the start between the window's first failure
        # and the visible one.
        try:
            earliest_in_window = failure_source.earliest_failure(project, since, episode.start, workload)
        except SourceUnavailableError:
            earliest_in_window = None
    if episode is None:
        return IncidentReport(project, workload, failures, episodes, None, None, (), lookback)

    # Failures still cut before the oldest episode hide its real start: its changes are read from the
    # start of the window instead.
    starts = [
        (since if failures.truncated_projects and index == 0 else item.start) - lookback
        for index, item in enumerate(episodes)
    ]
    # Beyond the project: the folders and organization above it, its Shared VPC host, and the projects
    # named as related (a project of shared secrets or databases).
    ancestors: list[str] = []
    ancestors_error = None
    if directory is not None:
        try:
            ancestors = directory.ancestors(project)
        except SourceUnavailableError as exc:
            ancestors_error = str(exc)
    host, host_error = None, None
    if network is not None:
        try:
            host = network.host_project(project)
        except SourceUnavailableError as exc:
            host_error = str(exc)
    others = [item for item in dict.fromkeys([*([host] if host else []), *related]) if item != project]
    picked = episodes.index(episode)

    def read(index: int, checked: bool) -> ChangesReport:
        # One small read per episode: a single read over a busy week is cut at its limit, and the
        # changes of the older episodes, the ones that explain them, are the first to go.
        return list_changes(
            starts[index],
            [project, *others],
            change_limit,
            source=audit,
            clock=clock,
            logs=logs if checked else None,
            until=episodes[index].start + AFTER_START,
            containers=ancestors,
        )

    def read_quietly(index: int) -> ChangesReport | None:
        try:
            return read(index, checked=False)
        except SourceUnavailableError:
            return None

    recent = [index for index in range(max(0, len(episodes) - MAX_EPISODES), len(episodes)) if index != picked]
    with ThreadPoolExecutor(max_workers=4) as pool:
        around = pool.submit(
            _metrics_around,
            metrics,
            project,
            metric_services(episode),
            earliest_in_window if earliest_in_window is not None else episode.start,
            episode.start,
            lookback,
            failures.collected_at,
        )
        changes = read(picked, checked=True)  # its errors are the answer's: raised, not hidden
        reads = dict(zip(recent, pool.map(read_quietly, recent), strict=True))
        service_metrics, metrics_errors = around.result()
    reads[picked] = changes
    episode_leads = tuple(
        rank_leads(reads[index].changes, item.groups, project) if reads.get(index) is not None else None
        for index, item in enumerate(episodes)
    )
    leads = episode_leads[picked] or ()

    access, access_error = None, None
    if iam is not None and parent is not None:
        names = {group.latest.workload for group in episode.groups if group.latest.workload != "unknown"}
        try:
            bindings = [
                binding
                for binding in iam.search_bindings(parent, AccessFilter(resource=f"projects/{project}/"), 2000)
                if any(_is_resource_of(binding.resource, name) for name in names)
            ]
            domains = iam.internal_domains(parent)
            access = tuple(Grant(binding, risks(binding, domains)) for binding in bindings)
        except SourceUnavailableError as exc:
            access_error = str(exc)
    return IncidentReport(
        project,
        workload,
        failures,
        episodes,
        episode,
        changes,
        leads,
        lookback,
        access,
        access_error,
        episode_leads,
        changes_read_in=(project, *others, *ancestors),
        ancestors_error=ancestors_error,
        earliest_in_window=earliest_in_window,
        metrics=service_metrics,
        metrics_source=metrics.description if metrics is not None else None,
        metrics_errors=metrics_errors,
        shared_vpc_source=network.description if network is not None else None,
        shared_vpc_host=host,
        shared_vpc_error=host_error,
    )


def _metrics_around(
    metrics: RequestMetrics | None,
    project: str,
    services: tuple[str, ...],
    first_known: datetime,
    start: datetime,
    lookback: timedelta,
    now: datetime,
) -> tuple[tuple[ServiceMetrics, ...], tuple[str, ...]]:
    """The metrics of each service from `lookback` before `first_known` to `lookback` after `start`."""
    if metrics is None or not services:
        return (), ()
    since = counted_since(first_known - lookback, now)
    until = min(start + lookback, now)
    step = step_for(since, until)

    def one(service: str) -> ServiceMetrics | str:
        try:
            return metrics.around(project, service, since, until, step)
        except SourceUnavailableError as exc:
            return f"{service}: {exc}"

    with ThreadPoolExecutor(max_workers=len(services)) as pool:
        results = list(pool.map(one, services))
    return (
        tuple(item for item in results if isinstance(item, ServiceMetrics)),
        tuple(item for item in results if isinstance(item, str)),
    )


def _read_back_to_start(
    project: str,
    since: datetime,
    match: FailureFilter,
    at: datetime | None,
    limit: int,
    source: FailureSource,
    clock: Callable[[], datetime],
) -> tuple[FailuresReport, tuple[Failure, ...]]:
    """The failures of an incident, read further back while the episode to investigate is the
    oldest one read and the read was cut: its start is only known once a quiet period shows before it.

    Reads are newest first, so a noisy outage fills the limit with its last hours. Each extra read
    takes the `limit` entries before the oldest one kept, at most MAX_READS_BACK times.
    """
    report, entries = _read_failures(since, frozenset({project}), limit, source, clock, match)
    for _ in range(MAX_READS_BACK):
        episodes = split_episodes(entries)
        if not report.truncated_projects or not episodes or pick_episode(episodes, at) is not episodes[0]:
            break
        oldest = min(failure.timestamp for failure in entries)
        # Up to the oldest entry included: entries of the same instant may have been cut; ids dedupe them.
        read = source.read_failures(
            [project], since, oldest + timedelta(microseconds=1), limit, match.workload, match.service
        )
        if read.unreachable:
            break
        known = {failure.log_entry_id for failure in entries}
        more = tuple(f for f in read.failures if match.matches(f) and f.log_entry_id not in known)
        if not more or min(failure.timestamp for failure in more) >= oldest:
            break  # no progress: the limit is filled by a single instant
        entries += more
        report = replace(report, groups=group_failures(entries), truncated_projects=read.truncated_projects)
    return report, entries


def _is_resource_of(resource: str, workload: str) -> bool:
    """`//run.googleapis.com/projects/p/locations/l/services/checkout` is checkout's."""
    return resource.lower().endswith(f"/{workload.lower()}")


def brief(
    since: datetime,
    ownership: Ownership | None = None,
    team: str | None = None,
    *,
    failure_source: FailureSource,
    audit: AuditEventSource,
    clock: Callable[[], datetime],
    directory: ProjectDirectory | None = None,
    parent: str | None = None,
    logs: FailureSource | None = None,
    failure_limit: int = 500,
    change_limit: int = 2000,
    audit_per_project: bool = True,
    metrics: RequestMetrics | None = None,
) -> Brief:
    """The morning brief: what failed and what changed since `since`, per team, with the sensitive
    changes (IAM, keys, roles, organization policies, firewalls) called out.

    With a team, only its projects are read; otherwise every project under `parent`. Failures and
    changes are read in parallel; their reports carry the contract (source, window, unreachable, cut).
    `audit_per_project` is False for an audit source that covers the parent in one query (a BigQuery sink).
    """
    projects: frozenset[str] = frozenset()
    if team is not None and ownership is not None:
        projects = ownership.team(team).read_projects
    with ThreadPoolExecutor(max_workers=2) as pool:
        failures = pool.submit(
            list_failures,
            since,
            projects,
            failure_limit,
            source=failure_source,
            clock=clock,
            directory=directory,
            parent=parent,
            metrics=metrics,
        )
        changes = pool.submit(
            list_changes,
            since,
            projects,
            change_limit,
            source=audit,
            clock=clock,
            directory=directory if audit_per_project else None,
            parent=parent,
            logs=logs,
        )
        return build_brief(failures.result(), changes.result(), ownership, team)
