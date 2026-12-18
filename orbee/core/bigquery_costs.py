"""What BigQuery costs across the organization: the projects, principals and jobs that bill the most.

Read from INFORMATION_SCHEMA.JOBS_BY_ORGANIZATION, one query per region: no setup, 180 days of
history. Bytes billed are what on-demand queries pay for; slot time is what reservations pay for.
The dollar figure is an estimate at the on-demand list price, stated as such: it ignores the free
tier, discounts, regional prices and reservations.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

from orbee.core.errors import InvalidScopeError

ON_DEMAND_USD_PER_TIB = 6.25
"""On-demand list price in the US and EU multi-regions; other regions cost more or less."""
TIB = 2**40
DEFAULT_REGIONS = ("region-us", "region-eu")
"""Always read: a query on a public dataset runs there, without any dataset of the organization."""

PRICE_NOTE = (
    f"estimated_usd: bytes billed at the on-demand list price (${ON_DEMAND_USD_PER_TIB}/TiB), before the free "
    "tier, discounts and regional prices; jobs on a reservation are paid in slots, not bytes"
)

NOT_CHECKED = (
    "storage, streaming inserts, BI Engine and reservation commitments: only query jobs are read",
    "regions where the organization has no dataset, other than the US and EU multi-regions",
    "the query text: open a job from its link",
)


def region_of(location: str) -> str:
    """A dataset location (`EU`, `europe-west1`) → its INFORMATION_SCHEMA qualifier (`region-eu`)."""
    value = location.strip().lower()
    if not value:
        raise InvalidScopeError("a BigQuery region must not be blank")
    return value if value.startswith("region-") else f"region-{value}"


@dataclass(frozen=True, slots=True)
class Usage:
    """The query jobs of one project or principal: how many, the bytes billed, the slot time."""

    name: str
    jobs: int
    bytes_billed: int
    slot_ms: int

    @property
    def estimated_usd(self) -> float:
        return estimate_usd(self.bytes_billed)

    @property
    def slot_hours(self) -> float:
        return self.slot_ms / 3_600_000


@dataclass(frozen=True, slots=True)
class CostlyJob:
    project: str
    job_id: str
    region: str
    principal: str | None
    created: datetime
    statement_type: str | None
    bytes_billed: int
    slot_ms: int
    reservation: str | None = None

    @property
    def estimated_usd(self) -> float:
        return estimate_usd(self.bytes_billed)

    @property
    def slot_hours(self) -> float:
        return self.slot_ms / 3_600_000

    @property
    def console_url(self) -> str:
        location = self.region.removeprefix("region-")
        return (
            f"https://console.cloud.google.com/bigquery?project={self.project}"
            f"&j=bq:{location}:{self.job_id}&page=queryresults"
        )


@dataclass(frozen=True, slots=True)
class RegionUsage:
    """What one region's JOBS_BY_ORGANIZATION returned."""

    region: str
    total: Usage
    projects: tuple[Usage, ...]
    principals: tuple[Usage, ...]
    jobs: tuple[CostlyJob, ...]
    groups_cut: bool = False
    """More projects or principals than one query returns: the smallest are missing."""


@dataclass(frozen=True, slots=True)
class BigQueryCostReport:
    source: str
    scope: str
    since: datetime
    until: datetime
    collected_at: datetime
    regions: tuple[str, ...]
    """The regions read."""
    regions_from: str
    """How the regions were chosen: named by the caller, or the dataset locations of the organization."""
    total: Usage
    projects: tuple[Usage, ...]
    principals: tuple[Usage, ...]
    jobs: tuple[CostlyJob, ...]
    region_errors: tuple[str, ...] = ()
    """Regions that could not be read, with the reason: their cost is missing from every figure."""
    groups_cut: bool = False
    regions_error: str | None = None
    """Why the dataset locations could not be listed: only the default regions were read."""
    not_checked: tuple[str, ...] = field(default=NOT_CHECKED)

    @property
    def complete(self) -> bool:
        return not self.region_errors and not self.groups_cut and self.regions_error is None


def estimate_usd(bytes_billed: int) -> float:
    return round(bytes_billed / TIB * ON_DEMAND_USD_PER_TIB, 2)


def merge(
    reads: Iterable[RegionUsage], top: int
) -> tuple[Usage, tuple[Usage, ...], tuple[Usage, ...], tuple[CostlyJob, ...]]:
    """The regions summed: the total, the `top` projects and principals, the `top` jobs, costliest first."""
    reads = list(reads)
    total = _sum("total", [read.total for read in reads])
    projects = _top([usage for read in reads for usage in read.projects], top)
    principals = _top([usage for read in reads for usage in read.principals], top)
    jobs = sorted((job for read in reads for job in read.jobs), key=_job_cost, reverse=True)[:top]
    return total, projects, principals, tuple(jobs)


def _top(usages: list[Usage], top: int) -> tuple[Usage, ...]:
    by_name: dict[str, list[Usage]] = {}
    for usage in usages:
        by_name.setdefault(usage.name, []).append(usage)
    summed = [_sum(name, items) for name, items in by_name.items()]
    return tuple(sorted(summed, key=_usage_cost, reverse=True)[:top])


def _sum(name: str, usages: list[Usage]) -> Usage:
    return Usage(
        name,
        sum(usage.jobs for usage in usages),
        sum(usage.bytes_billed for usage in usages),
        sum(usage.slot_ms for usage in usages),
    )


def _usage_cost(usage: Usage) -> tuple[int, int, str]:
    return (usage.bytes_billed, usage.slot_ms, usage.name)


def _job_cost(job: CostlyJob) -> tuple[int, int, datetime]:
    return (job.bytes_billed, job.slot_ms, job.created)


def format_bytes(value: int) -> str:
    """1536 → `1.5 KiB`, in binary units like BigQuery bills them."""
    size = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024 or unit == "TiB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    raise AssertionError("unreachable")
