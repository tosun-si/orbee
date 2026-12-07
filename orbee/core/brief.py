"""The morning brief: what failed, what changed and which changes are sensitive, per team.

A team owns whole projects, and workloads inside shared projects. Nothing is hidden by the
ownership file: what no team owns is reported as unassigned.
"""

from __future__ import annotations

import tomllib
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from orbee.core.changes import ChangeEvent, ChangesReport
from orbee.core.errors import ConfigurationError, InvalidScopeError
from orbee.core.failures import FailureGroup, FailuresReport
from orbee.core.incident import touches
from orbee.core.requests import ServerErrorCount

SENSITIVE_MARKERS = (
    "setiampolicy",
    "serviceaccountkey",
    "createrole",
    "updaterole",
    "deleterole",
    "orgpolicy",
    "firewalls.",
    "deleteproject",
    "accesscontextmanager",
)
"""Method fragments of sensitive changes: IAM policies, service account keys, custom roles,
organization policies, firewall rules, project deletion, VPC Service Controls perimeters and access
levels."""

UNASSIGNED = "unassigned"
ORGANIZATION = "organization"


def is_sensitive(change: ChangeEvent) -> bool:
    method = change.method.lower()
    return any(marker in method for marker in SENSITIVE_MARKERS)


@dataclass(frozen=True, slots=True)
class Team:
    """`projects` are owned whole; `workloads` are (project, workload) pairs inside shared projects."""

    name: str
    projects: frozenset[str] = frozenset()
    workloads: frozenset[tuple[str, str]] = frozenset()

    @property
    def read_projects(self) -> frozenset[str]:
        """Every project to read for this team."""
        return self.projects | {project for project, _ in self.workloads}

    def owns_failure(self, group: FailureGroup) -> bool:
        failure = group.latest
        if failure.project_id in self.projects:
            return True
        return any(
            project == failure.project_id and workload.lower() == failure.workload.lower()
            for project, workload in self.workloads
        )

    def owns_server_errors(self, item: ServerErrorCount) -> bool:
        if item.project_id in self.projects:
            return True
        return (item.project_id, item.service.lower()) in {(p, w.lower()) for p, w in self.workloads}

    def owns_change(self, change: ChangeEvent) -> bool:
        if change.project_id in self.projects:
            return True
        return any(project == change.project_id and touches(change, workload) for project, workload in self.workloads)


@dataclass(frozen=True, slots=True)
class Ownership:
    teams: tuple[Team, ...]

    def team(self, name: str) -> Team:
        for team in self.teams:
            if team.name == name:
                return team
        known = ", ".join(team.name for team in self.teams) or "none"
        raise InvalidScopeError(f"no team {name!r} in the ownership file (teams: {known})")


def parse_ownership(text: str, origin: str = "ownership file") -> Ownership:
    """Teams from TOML:

    [teams.payments]
    projects = ["billing-prd", "billing-dev"]
    workloads = ["shared-prd/checkout"]   # project/workload, in a shared project
    """
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigurationError(f"{origin}: invalid TOML: {exc}") from exc
    teams = data.get("teams")
    if not isinstance(teams, dict) or not teams:
        raise ConfigurationError(f"{origin}: no [teams.<name>] table")
    parsed: list[Team] = []
    for name, table in teams.items():
        if not isinstance(table, dict):
            raise ConfigurationError(f"{origin}: teams.{name} must be a table")
        projects = _strings(table.get("projects", []), f"{origin}: teams.{name}.projects")
        workloads = []
        for item in _strings(table.get("workloads", []), f"{origin}: teams.{name}.workloads"):
            project, _, workload = item.partition("/")
            if not project or not workload or "/" in workload:
                raise ConfigurationError(f"{origin}: teams.{name}.workloads: {item!r} is not project/workload")
            workloads.append((project, workload))
        if not projects and not workloads:
            raise ConfigurationError(f"{origin}: teams.{name} owns no project and no workload")
        parsed.append(Team(name, frozenset(projects), frozenset(workloads)))
    return Ownership(tuple(parsed))


def _strings(value: object, where: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ConfigurationError(f"{where} must be a list of names")
    return value


@dataclass(frozen=True, slots=True)
class SensitiveGroup:
    """The sensitive changes of one actor, by one method, to one resource: a Terraform apply rewrites
    the same IAM policy many times, and an audit log may record one call under two method names."""

    actor: str | None
    method: str
    resource_name: str
    count: int
    first: datetime
    latest: ChangeEvent

    @property
    def by_person(self) -> bool:
        """Done by a person, not by a service account (CI, Terraform, a workload)."""
        return self.actor is not None and not self.actor.endswith(".gserviceaccount.com")


def group_sensitive(changes: Iterable[ChangeEvent]) -> tuple[SensitiveGroup, ...]:
    """Sensitive changes per actor, short method name and resource; people first, then the most recent."""
    buckets: dict[tuple[str | None, str, str], list[ChangeEvent]] = {}
    for change in changes:
        if is_sensitive(change):
            key = (change.actor, change.method.rsplit(".", 1)[-1], change.resource_name)
            buckets.setdefault(key, []).append(change)
    groups = [
        SensitiveGroup(
            actor,
            method,
            resource,
            len(items),
            min(item.timestamp for item in items),
            max(items, key=lambda item: item.timestamp),
        )
        for (actor, method, resource), items in buckets.items()
    ]
    groups.sort(key=lambda group: group.latest.timestamp, reverse=True)
    groups.sort(key=lambda group: not group.by_person)
    return tuple(groups)


@dataclass(frozen=True, slots=True)
class TeamBrief:
    """What one team (or no team) has to look at: its failures, its changes, the sensitive ones."""

    name: str
    projects: tuple[str, ...]
    failures: tuple[FailureGroup, ...]
    changes: tuple[ChangeEvent, ...]
    server_errors: tuple[ServerErrorCount, ...] = ()
    """The exact 5xx counts of its Cloud Run services, when a metrics source was read."""

    @property
    def requests_failed(self) -> int:
        return sum(item.count for item in self.server_errors)

    @property
    def sensitive(self) -> tuple[ChangeEvent, ...]:
        return tuple(change for change in self.changes if is_sensitive(change))

    @property
    def sensitive_groups(self) -> tuple[SensitiveGroup, ...]:
        return group_sensitive(self.changes)

    @property
    def failed_entries(self) -> int:
        return sum(group.count for group in self.failures)

    def changes_per_project(self) -> list[tuple[str, int]]:
        counts = Counter(change.project_id or change.container for change in self.changes)
        return counts.most_common()

    def top_actors(self, limit: int = 5) -> list[tuple[str, int]]:
        return Counter(change.actor or "unknown" for change in self.changes).most_common(limit)

    @property
    def quiet(self) -> bool:
        return not self.failures and not self.changes and not self.server_errors


@dataclass(frozen=True, slots=True)
class Brief:
    """The brief and its contract: the failures and changes reports it was built from."""

    failures: FailuresReport
    changes: ChangesReport
    teams: tuple[TeamBrief, ...]
    team: str | None = None
    """The team asked for, None for every team."""

    @property
    def complete(self) -> bool:
        return self.failures.complete and self.changes.complete


def build_brief(
    failures: FailuresReport, changes: ChangesReport, ownership: Ownership | None, team: str | None = None
) -> Brief:
    """Splits the failures and changes per team; without ownership, one section for the organization.

    With every team, what no team owns is a last section, `unassigned`: never dropped.
    """
    counts = failures.server_errors.counts if failures.server_errors is not None else ()
    if ownership is None:
        if team is not None:
            raise InvalidScopeError("a team needs an ownership file: set ORBEE_OWNERS or pass --owners")
        projects = tuple(sorted(failures.scope.projects | changes.scope.projects))
        section = TeamBrief(ORGANIZATION, projects, failures.groups, changes.changes, counts)
        return Brief(failures, changes, (section,))
    teams = (ownership.team(team),) if team is not None else ownership.teams
    sections = [_section(item, failures.groups, changes.changes, counts) for item in teams]
    if team is None:
        groups = tuple(g for g in failures.groups if not any(t.owns_failure(g) for t in teams))
        rest = tuple(c for c in changes.changes if not any(t.owns_change(c) for t in teams))
        errors = tuple(item for item in counts if not any(t.owns_server_errors(item) for t in teams))
        owned = set().union(*(t.read_projects for t in teams))
        everything = failures.scope.projects | changes.scope.projects
        sections.append(TeamBrief(UNASSIGNED, tuple(sorted(everything - owned)), groups, rest, errors))
    return Brief(failures, changes, tuple(sections), team)


def _section(
    team: Team,
    groups: Iterable[FailureGroup],
    changes: Iterable[ChangeEvent],
    counts: Iterable[ServerErrorCount],
) -> TeamBrief:
    return TeamBrief(
        team.name,
        tuple(sorted(team.read_projects)),
        tuple(group for group in groups if team.owns_failure(group)),
        tuple(change for change in changes if team.owns_change(change)),
        tuple(item for item in counts if team.owns_server_errors(item)),
    )
