"""What runs for nothing across the organization: Google's recommendations to remove or shrink.

Read from the Recommender API, which answers one (project, location, recommender) at a time and
accepts no wildcard location: Orbee asks only where Cloud Asset Inventory finds a resource the
recommender looks at. Unattended projects are the exception: one call on the organization lists
them all. Recommendations are to check, never applied: Orbee is read-only.

The saving is Google's estimate (`primaryImpact.costProjection`), at list price, ramped to a month;
most recommendations carry none (an unattended project is a security and cleanup matter).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum

MONTH = timedelta(days=30)
DEFAULT_MAX_CALLS = 90
"""Recommender calls per answer: the read quota is 100 a minute on an organization without paid support."""


class Kind(StrEnum):
    IDLE = "idle"
    """Unused: remove it (a VM, a disk, an IP address, an image, a Cloud SQL instance)."""
    OVERSIZED = "oversized"
    """Bigger than its use: a smaller machine type or tier. Can also propose a bigger one."""
    COST = "cost"
    """Configured to cost more than needed (Cloud Run CPU allocation)."""
    UNATTENDED = "unattended"
    """A project nobody seems to use: reclaim it or delete it."""


@dataclass(frozen=True, slots=True)
class Recommender:
    id: str
    kind: Kind
    what: str
    permission: str
    """The `.list` permission, on the project (or the organization for unattended projects)."""


VM_IDLE = Recommender(
    "google.compute.instance.IdleResourceRecommender",
    Kind.IDLE,
    "idle VM",
    "recommender.computeInstanceIdleResourceRecommendations.list",
)
VM_MACHINE_TYPE = Recommender(
    "google.compute.instance.MachineTypeRecommender",
    Kind.OVERSIZED,
    "VM machine type",
    "recommender.computeInstanceMachineTypeRecommendations.list",
)
MIG_MACHINE_TYPE = Recommender(
    "google.compute.instanceGroupManager.MachineTypeRecommender",
    Kind.OVERSIZED,
    "instance group machine type",
    "recommender.computeInstanceGroupManagerMachineTypeRecommendations.list",
)
DISK_IDLE = Recommender(
    "google.compute.disk.IdleResourceRecommender",
    Kind.IDLE,
    "idle disk",
    "recommender.computeDiskIdleResourceRecommendations.list",
)
ADDRESS_IDLE = Recommender(
    "google.compute.address.IdleResourceRecommender",
    Kind.IDLE,
    "idle IP address",
    "recommender.computeAddressIdleResourceRecommendations.list",
)
IMAGE_IDLE = Recommender(
    "google.compute.image.IdleResourceRecommender",
    Kind.IDLE,
    "idle image",
    "recommender.computeImageIdleResourceRecommendations.list",
)
SQL_IDLE = Recommender(
    "google.cloudsql.instance.IdleRecommender",
    Kind.IDLE,
    "idle Cloud SQL instance",
    "recommender.cloudsqlIdleInstanceRecommendations.list",
)
SQL_OVERSIZED = Recommender(
    "google.cloudsql.instance.OverprovisionedRecommender",
    Kind.OVERSIZED,
    "overprovisioned Cloud SQL instance",
    "recommender.cloudsqlOverprovisionedInstanceRecommendations.list",
)
RUN_COST = Recommender(
    "google.run.service.CostRecommender",
    Kind.COST,
    "Cloud Run CPU allocation",
    "recommender.runServiceCostRecommendations.list",
)
UNATTENDED = Recommender(
    "google.resourcemanager.projectUtilization.Recommender",
    Kind.UNATTENDED,
    "unattended project",
    "recommender.resourcemanagerProjectUtilizationRecommendations.list",
)

BY_ASSET_TYPE: dict[str, tuple[Recommender, ...]] = {
    "compute.googleapis.com/Instance": (VM_IDLE, VM_MACHINE_TYPE),
    "compute.googleapis.com/InstanceGroupManager": (MIG_MACHINE_TYPE,),
    "compute.googleapis.com/Disk": (DISK_IDLE,),
    "compute.googleapis.com/Address": (ADDRESS_IDLE,),
    "compute.googleapis.com/Image": (IMAGE_IDLE,),
    "sqladmin.googleapis.com/Instance": (SQL_IDLE, SQL_OVERSIZED),
    "run.googleapis.com/Service": (RUN_COST,),
}
"""The resources Cloud Asset Inventory finds, and the recommenders that look at them."""

RECOMMENDERS = tuple(dict.fromkeys([*(r for rs in BY_ASSET_TYPE.values() for r in rs), UNATTENDED]))
PERMISSIONS = tuple(recommender.permission for recommender in RECOMMENDERS)

KEPT_STATES = ("ACTIVE", "CLAIMED")
"""Open recommendations; SUCCEEDED and FAILED ones were acted on, DISMISSED ones are not listed."""

SAVING_NOTE = (
    "monthly_saving: Google's estimate at list price, before negotiated prices and discounts, ramped to 30 days; "
    "a recommendation without one has no cost estimate, not a zero cost"
)

NOT_CHECKED = (
    "commitments (CUD), BigQuery partitioning, GKE, reservations and bucket soft delete: not read",
    "resources younger than the observation period of their recommender (about two weeks for a VM): "
    "nothing proposed yet",
    "the dismissed recommendations",
)


@dataclass(frozen=True, slots=True)
class Money:
    currency: str
    amount: float


@dataclass(frozen=True, slots=True)
class Recommendation:
    recommender: Recommender
    name: str
    """The recommendation's resource name: `gcloud recommender recommendations describe` takes it."""
    project: str
    """The project number the recommendation is about."""
    location: str
    target: str
    """The resource it is about, as a full resource name."""
    description: str
    subtype: str | None
    priority: str | None
    state: str
    last_refresh: datetime | None
    monthly_cost: Money | None = None
    """Google's cost projection over a month: negative is a saving, positive a rise (a bigger machine)."""

    @property
    def monthly_saving(self) -> Money | None:
        if self.monthly_cost is None or self.monthly_cost.amount >= 0:
            return None
        return Money(self.monthly_cost.currency, round(-self.monthly_cost.amount, 2))


def monthly(currency: str, amount: float, duration: timedelta) -> Money | None:
    """A cost projected over `duration`, ramped to 30 days; None without a duration."""
    if duration <= timedelta(0):
        return None
    return Money(currency, round(amount * (MONTH / duration), 2))


@dataclass(frozen=True, slots=True)
class Resource:
    """A resource Cloud Asset Inventory found under the parent."""

    asset_type: str
    project: str
    """The project number."""
    location: str


@dataclass(frozen=True, slots=True)
class Inventory:
    resources: tuple[Resource, ...]
    projects: dict[str, str]
    """Project number → project ID, for the active projects under the parent."""
    organization: str | None
    """`organizations/N`: where unattended projects are listed."""


@dataclass(frozen=True, slots=True)
class RecommenderCall:
    """One Recommender call: a recommender, in a project, at a location."""

    project: str
    location: str
    recommender: Recommender

    @property
    def parent(self) -> str:
        return f"projects/{self.project}/locations/{self.location}/recommenders/{self.recommender.id}"


def targets(resources: Iterable[Resource]) -> tuple[RecommenderCall, ...]:
    """The calls to make, once per (project, location, recommender), in a stable order."""
    found = {
        RecommenderCall(resource.project, resource.location, recommender)
        for resource in resources
        for recommender in BY_ASSET_TYPE.get(resource.asset_type, ())
    }
    return tuple(sorted(found, key=lambda target: (target.project, target.location, target.recommender.id)))


@dataclass(frozen=True, slots=True)
class NotRead:
    target: str
    reason: str


@dataclass(frozen=True, slots=True)
class Saving:
    """The recommendations of one project or kind, and the savings Google estimates, per currency."""

    name: str
    recommendations: int
    monthly_savings: tuple[Money, ...]


@dataclass(frozen=True, slots=True)
class WasteReport:
    source: str
    scope: str
    collected_at: datetime
    recommendations: tuple[Recommendation, ...]
    projects: dict[str, str]
    """Project number → project ID."""
    resources_found: int
    calls: int
    evaluated: int
    """(project, location, recommender) read without error, unattended projects included."""
    not_read: tuple[NotRead, ...] = ()
    over_budget: int = 0
    """Calls left out by max_calls: their recommendations are missing."""
    not_checked: tuple[str, ...] = field(default=NOT_CHECKED)

    @property
    def complete(self) -> bool:
        return not self.not_read and not self.over_budget

    def project_id(self, number: str) -> str:
        return self.projects.get(number, number)

    @property
    def total(self) -> tuple[Money, ...]:
        return sum_savings(self.recommendations)

    def by_project(self) -> tuple[Saving, ...]:
        return _group(self.recommendations, lambda item: self.project_id(item.project))

    def by_kind(self) -> tuple[Saving, ...]:
        return _group(self.recommendations, lambda item: item.recommender.kind.value)


def sum_savings(recommendations: Iterable[Recommendation]) -> tuple[Money, ...]:
    """The savings per currency, largest first: never converted."""
    totals: dict[str, float] = {}
    for item in recommendations:
        saving = item.monthly_saving
        if saving is not None:
            totals[saving.currency] = totals.get(saving.currency, 0.0) + saving.amount
    return tuple(
        sorted((Money(currency, round(amount, 2)) for currency, amount in totals.items()), key=lambda m: -m.amount)
    )


def _group(recommendations: Iterable[Recommendation], key: Callable[[Recommendation], str]) -> tuple[Saving, ...]:
    groups: dict[str, list[Recommendation]] = {}
    for item in recommendations:
        groups.setdefault(key(item), []).append(item)
    summed = [Saving(name, len(items), sum_savings(items)) for name, items in groups.items()]
    return tuple(sorted(summed, key=lambda s: (-sum(m.amount for m in s.monthly_savings), -s.recommendations, s.name)))


def ranked(recommendations: Iterable[Recommendation]) -> tuple[Recommendation, ...]:
    """The largest saving first, then by priority (P1 first)."""

    def key(item: Recommendation):
        saving = item.monthly_saving
        return (-(saving.amount if saving else 0.0), item.priority or "P9", item.name)

    return tuple(sorted(recommendations, key=key))


def console_url(project_id: str) -> str:
    """The Recommendation Hub of a project: the recommendation, its insight and how to act on it."""
    return f"https://console.cloud.google.com/home/recommendations?project={project_id}"
