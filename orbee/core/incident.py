"""Incident: the failures of a workload and the changes around them, on one timeline, with ranked leads.

A lead is a change that happened before the first failure and could explain it. The ranking is a
rule anyone can check, never a verdict: same workload and close in time is strong, a cross-cutting
change of the project (IAM, secret, network, database, API) is possible, anything else is unlikely,
and a change after the first failure is excluded because it cannot have started it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum

from orbee.core.access import Grant
from orbee.core.changes import ChangeEvent, ChangesReport
from orbee.core.failures import CLOUD_RUN, Failure, FailureGroup, FailuresReport, group_failures
from orbee.core.requests import Phase, ServiceMetrics

EPISODE_GAP = timedelta(minutes=30)
"""Failures further apart than this, with nothing failing in between, are separate episodes."""

AFTER_START = timedelta(minutes=15)
"""Changes are read until this long after the start of the episode: a rollback or a fix shows there."""

MAX_EPISODES = 15
"""Episodes that get their leads, the most recent first; older ones are listed, not analyzed."""

MAX_METRIC_SERVICES = 3
"""Cloud Run services of an episode whose metrics are read around its start, the most failing first."""

MAX_READS_BACK = 4
"""Extra reads of `failure_limit` entries, further back, to find the quiet period before a cut episode."""

STRONG_DELAY = timedelta(minutes=15)
"""A change of the failing workload this close before the first failure is a strong lead."""

CROSS_CUTTING_MARKERS = (
    "setiampolicy",
    "secretmanager",
    "secrets.",
    "addsecretversion",
    "destroysecretversion",
    "compute.networks",
    "compute.subnetworks",
    "compute.firewalls",
    "compute.routes",
    "xpnresource",
    "cloudsql",
    "sqladmin",
    "serviceusage",
    "vpcaccess",
    "accesscontextmanager",
)
"""Method fragments of changes that can break a workload without touching it: access, secrets,
network, database, APIs, VPC Service Controls perimeters and access levels. Matched on the lowercased method name."""


class LeadKind(StrEnum):
    WORKLOAD = "workload"
    """The failing workload itself: deployed, updated, deleted, its access changed."""
    OTHER_WORKLOAD = "other_workload"
    """Another service or job of the project, shortly before: a dependency, a shared backend."""
    CROSS_CUTTING = "cross_cutting"
    """Access, secret, network, database or API of the project."""
    OTHER = "other"


class LeadStrength(StrEnum):
    STRONG = "strong"
    """A change of the failing workload itself, shortly before the first failure."""
    POSSIBLE = "possible"
    """A change of the workload earlier in the window, another workload of the project shortly before,
    or a cross-cutting change of the project."""
    UNLIKELY = "unlikely"
    """Another change of the project before the first failure, unrelated by its method."""
    EXCLUDED = "excluded"
    """After the first failure: it cannot have started the incident (it may be a fix or a rollback)."""


_ORDER = {LeadStrength.STRONG: 0, LeadStrength.POSSIBLE: 1, LeadStrength.UNLIKELY: 2, LeadStrength.EXCLUDED: 3}
_KIND_ORDER = {LeadKind.WORKLOAD: 0, LeadKind.OTHER_WORKLOAD: 1, LeadKind.CROSS_CUTTING: 2, LeadKind.OTHER: 3}
_WORKLOAD_KINDS = ("services", "jobs", "environments", "functions")
_VERSION = re.compile(r"/(versions|revisions|executions)/[^/]+$")


@dataclass(frozen=True, slots=True)
class Lead:
    """The changes of one resource, ranked as one lead: `change` is the closest to the start."""

    change: ChangeEvent
    strength: LeadStrength
    kind: LeadKind
    reason: str
    seconds_before: float
    """Seconds between `change` and the first failure; negative when the change came after."""
    changes: int = 1
    methods: tuple[str, ...] = ()


def rank_leads(
    changes: Iterable[ChangeEvent], groups: Iterable[FailureGroup], project: str | None = None
) -> tuple[Lead, ...]:
    """The changes as leads for the failures, one per resource, strongest, most related and closest first.

    With `project`, a change made elsewhere (a folder, the organization, a related project) cannot
    touch the failing workload: it is possible when cross-cutting, unlikely otherwise.
    """
    groups = tuple(groups)
    if not groups:
        return ()
    first_failure = min(group.first_seen for group in groups)
    workloads = {group.latest.workload.lower() for group in groups if group.latest.workload != "unknown"}
    by_resource: dict[tuple[str, bool], list[Lead]] = {}
    for change in changes:
        lead = _lead(change, first_failure, workloads, project)
        # Before and after the start are told apart: a rollback is not the change it undoes.
        # Cloud Run v1 (`namespaces/p/services/s`) and v2 (`projects/p/locations/l/services/s`) name the same service.
        workload = _workload_of(change)
        resource = f"workload:{workload}" if workload else _VERSION.sub("", change.resource_name) or change.method
        key = (resource, lead.strength is LeadStrength.EXCLUDED)
        by_resource.setdefault(key, []).append(lead)
    merged = [_merge(leads) for leads in by_resource.values()]
    return tuple(
        sorted(merged, key=lambda lead: (_ORDER[lead.strength], _KIND_ORDER[lead.kind], abs(lead.seconds_before)))
    )


def _merge(leads: list[Lead]) -> Lead:
    """The strongest lead of a resource, closest to the start, counting the others."""
    best = min(leads, key=lambda lead: (_ORDER[lead.strength], abs(lead.seconds_before)))
    methods = tuple(sorted({lead.change.method for lead in leads}))
    return replace(best, changes=len(leads), methods=methods)


def _lead(change: ChangeEvent, first_failure: datetime, workloads: set[str], project: str | None) -> Lead:
    before = (first_failure - change.timestamp).total_seconds()
    delay = _duration(abs(before))
    outside = project is not None and change.project_id != project
    touched = None if outside else next((name for name in sorted(workloads) if touches(change, name)), None)
    other = _workload_of(change) if touched is None and not outside else None
    kind = (
        LeadKind.WORKLOAD
        if touched is not None
        else LeadKind.OTHER_WORKLOAD
        if other is not None
        else LeadKind.CROSS_CUTTING
        if any(marker in change.method.lower() for marker in CROSS_CUTTING_MARKERS)
        else LeadKind.OTHER
    )
    if before < 0:
        return Lead(change, LeadStrength.EXCLUDED, kind, f"{delay} after the first failure", before)
    if outside:
        where = change.project_id or change.container
        if kind is LeadKind.CROSS_CUTTING:
            reason = f"cross-cutting change in {where}, outside the project, {delay} before"
            return Lead(change, LeadStrength.POSSIBLE, kind, reason, before)
        return Lead(
            change, LeadStrength.UNLIKELY, kind, f"change in {where}, outside the project, {delay} before", before
        )
    close = before <= STRONG_DELAY.total_seconds()
    if kind is LeadKind.WORKLOAD:
        strength = LeadStrength.STRONG if close else LeadStrength.POSSIBLE
        return Lead(change, strength, kind, f"changes {touched}, {delay} before the first failure", before)
    if kind is LeadKind.OTHER_WORKLOAD and close:
        reason = f"changes {other}, another workload of the project (a dependency?), {delay} before"
        return Lead(change, LeadStrength.POSSIBLE, kind, reason, before)
    if kind is LeadKind.CROSS_CUTTING:
        reason = f"cross-cutting change of the project (access, secret, network, database or API), {delay} before"
        return Lead(change, LeadStrength.POSSIBLE, kind, reason, before)
    return Lead(change, LeadStrength.UNLIKELY, kind, f"other change of the project, {delay} before", before)


def touches(change: ChangeEvent, workload: str) -> bool:
    """The change's resource is the workload: `.../services/checkout`, `.../jobs/etl`, its revisions."""
    resource = change.resource_name.lower()
    return any(
        resource.endswith(f"/{kind}/{workload}") or f"/{kind}/{workload}/" in resource for kind in _WORKLOAD_KINDS
    )


def _workload_of(change: ChangeEvent) -> str | None:
    """The service, job, environment or function a change is on, if any."""
    parts = change.resource_name.split("/")
    for index, part in enumerate(parts[:-1]):
        if part in _WORKLOAD_KINDS:
            return parts[index + 1]
    return None


def _duration(seconds: float) -> str:
    if seconds < 90:
        return f"{seconds:.0f} s"
    if seconds < 90 * 60:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


@dataclass(frozen=True, slots=True)
class Episode:
    """The failures between two quiet periods longer than EPISODE_GAP, grouped: one incident."""

    groups: tuple[FailureGroup, ...]

    @property
    def start(self) -> datetime:
        return min(group.first_seen for group in self.groups)

    @property
    def end(self) -> datetime:
        return max(group.last_seen for group in self.groups)


def split_episodes(failures: Iterable[Failure], gap: timedelta = EPISODE_GAP) -> tuple[Episode, ...]:
    """Episodes in time order, cut where nothing failed for longer than `gap`, from the entries'
    own times: an error that comes back days later starts a new episode, even with the same headline.
    """
    episodes: list[list[Failure]] = []
    previous: datetime | None = None
    for failure in sorted(failures, key=lambda item: item.timestamp):
        if previous is None or failure.timestamp - previous > gap:
            episodes.append([])
        episodes[-1].append(failure)
        previous = failure.timestamp
    return tuple(Episode(group_failures(entries)) for entries in episodes)


def pick_episode(episodes: tuple[Episode, ...], at: datetime | None) -> Episode | None:
    """The episode containing `at`, else the last one started before it, else the latest one.

    Compared to the second: answers show times to the second, and an `at` copied from one
    (10:29:37) must pick the episode that started at 10:29:37.023, not the one before it.
    """
    if not episodes:
        return None
    if at is None:
        return episodes[-1]
    containing = [episode for episode in episodes if _floor_second(episode.start) <= at <= _ceil_second(episode.end)]
    if containing:
        return containing[-1]
    before = [episode for episode in episodes if _floor_second(episode.start) <= at]
    return before[-1] if before else episodes[0]


def _floor_second(moment: datetime) -> datetime:
    return moment.replace(microsecond=0)


def _ceil_second(moment: datetime) -> datetime:
    return moment if not moment.microsecond else moment.replace(microsecond=0) + timedelta(seconds=1)


@dataclass(frozen=True, slots=True)
class MetricsAtStart:
    """One service's metrics read against the start of the episode (its first failure logged).

    `errors_start` is when its 5xx started per the metrics, at the step's precision: before the
    first failure logged when the logs were cut, or when the first 5xx were not logged at ERROR.
    `failing_from_first_step`: 5xx from the first step read, the start is earlier still.
    """

    metrics: ServiceMetrics
    before: Phase | None
    after: Phase | None
    errors_start: datetime | None
    failing_from_first_step: bool


def metric_services(episode: Episode) -> tuple[str, ...]:
    """The Cloud Run services failing in the episode, the most error entries first."""
    counts: dict[str, int] = {}
    for group in episode.groups:
        failure = group.latest
        if failure.service == CLOUD_RUN and failure.execution is None and failure.workload != "unknown":
            counts[failure.workload] = counts.get(failure.workload, 0) + group.count
    return tuple(sorted(counts, key=lambda name: -counts[name]))[:MAX_METRIC_SERVICES]


@dataclass(frozen=True, slots=True)
class IncidentReport:
    """One episode of the failures of a project (or one workload), the changes around its start
    and the leads. `episodes` are all the episodes of the window: the agent can ask for another.

    `lookback` is how far before the start changes were read. `access` is who can reach the
    failing workloads, None when it was not read, with `access_error` saying why.
    """

    project: str
    workload: str | None
    failures: FailuresReport
    episodes: tuple[Episode, ...]
    episode: Episode | None
    changes: ChangesReport | None
    leads: tuple[Lead, ...]
    lookback: timedelta
    access: tuple[Grant, ...] | None = None
    access_error: str | None = None
    episode_leads: tuple[tuple[Lead, ...] | None, ...] = ()
    """The leads of every episode, in the order of `episodes`; None for one not analyzed."""
    changes_read_in: tuple[str, ...] = ()
    """Where the changes were read: the project, the related projects, the folders and organization above."""
    ancestors_error: str | None = None
    earliest_in_window: datetime | None = None
    """When the start is uncertain: the oldest failure of the window, so the episode started between
    it and its visible start. None when the start is known or this could not be read."""
    metrics: tuple[ServiceMetrics, ...] = ()
    """The metrics of the episode's Cloud Run services around its start, when a metrics source was read."""
    metrics_source: str | None = None
    metrics_errors: tuple[str, ...] = ()
    """Why the metrics of a service could not be read."""
    shared_vpc_source: str | None = None
    """Where the Shared VPC host was looked up; None when it was not."""
    shared_vpc_host: str | None = None
    """The Shared VPC host found for the project, its changes read too; None when there is none."""
    shared_vpc_error: str | None = None
    """Why the Shared VPC host could not be read."""

    @property
    def first_failure(self) -> datetime | None:
        return self.episode.start if self.episode else None

    def metrics_at_start(self) -> tuple[MetricsAtStart, ...]:
        start = self.first_failure
        if start is None:
            return ()
        return tuple(
            MetricsAtStart(
                item,
                item.phase(item.since, start),
                item.phase(start, item.until),
                item.errors_start(start + item.step, EPISODE_GAP),
                item.failing_from_first_step(start + item.step, EPISODE_GAP),
            )
            for item in self.metrics
        )

    @property
    def last_failure(self) -> datetime | None:
        return self.episode.end if self.episode else None

    @property
    def start_uncertain(self) -> bool:
        """The investigated episode is the oldest one read and the failures were cut: it may have
        started before its visible start. A later episode starts after a quiet period: its start is known.
        """
        return self.cut_at_start(self.episode)

    @property
    def failing_at_window_start(self) -> bool:
        """The window's first failure is within EPISODE_GAP of its start: the outage may predate the window."""
        return (
            self.earliest_in_window is not None and self.earliest_in_window - self.failures.scope.since <= EPISODE_GAP
        )

    def cut_at_start(self, episode: Episode | None) -> bool:
        """`episode` is the oldest one read and the failures were cut before it."""
        return (
            bool(self.failures.truncated_projects)
            and episode is not None
            and bool(self.episodes)
            and episode is self.episodes[0]
        )

    @property
    def complete(self) -> bool:
        return self.failures.complete and (self.changes is None or self.changes.complete)
