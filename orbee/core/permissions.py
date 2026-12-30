"""What Orbee needs to read, and where: the permission catalog behind `orbee doctor` and the custom role.

Every permission here is a read. The list is the proof that Orbee is read-only: a security
team checks this list, not a promise.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

CUSTOM_ROLE_ID = "orbeeReader"
CUSTOM_ROLE_TITLE = "Orbee Reader"
CUSTOM_ROLE_DESCRIPTION = (
    "Read-only: list the projects and folders, read their logs, metrics, IAM policies, Shared VPC host, query jobs "
    "and recommendations."
)

READER_PERMISSIONS = (
    "bigquery.jobs.listAll",
    "cloudasset.assets.analyzeIamPolicy",
    "cloudasset.assets.searchAllIamPolicies",
    "cloudasset.assets.searchAllResources",
    "compute.projects.get",
    "logging.logEntries.list",
    "monitoring.timeSeries.list",
    "recommender.cloudsqlIdleInstanceRecommendations.list",
    "recommender.cloudsqlOverprovisionedInstanceRecommendations.list",
    "recommender.computeAddressIdleResourceRecommendations.list",
    "recommender.computeDiskIdleResourceRecommendations.list",
    "recommender.computeImageIdleResourceRecommendations.list",
    "recommender.computeInstanceGroupManagerMachineTypeRecommendations.list",
    "recommender.computeInstanceIdleResourceRecommendations.list",
    "recommender.computeInstanceMachineTypeRecommendations.list",
    "recommender.resourcemanagerProjectUtilizationRecommendations.list",
    "recommender.runServiceCostRecommendations.list",
    "resourcemanager.folders.get",
    "resourcemanager.projects.get",
)
"""The custom role, granted on the organization or folder and inherited by every project below.

`resourcemanager.*.get` decides which projects and folders the searches return,
`logging.logEntries.list` reads the logs; no `logging.views.access` is needed for the _Default bucket.
`monitoring.timeSeries.list` counts the 5xx of the Cloud Run services, exact where the logs are cut.
`cloudasset.assets.searchAllIamPolicies` lists the IAM bindings of everything below the parent;
with `analyzeIamPolicy` and `searchAllResources`, Policy Analyzer answers "can X reach Y" (`orbee can`).
`bigquery.jobs.listAll` reads the query jobs of the organization, never their results (`orbee bigquery-costs`).
`compute.projects.get` finds the Shared VPC host of a project in incident, whose changes are read too.
`recommender.*Recommendations.list` read Google's recommendations to remove or shrink, never act on them
(`orbee waste`); `searchAllResources` tells where to ask.
"""


class Target(StrEnum):
    PARENT = "parent"
    """The organization or folder Orbee covers."""
    PROJECT = "project"
    """A project named explicitly, without a parent."""
    HOST_PROJECT = "host_project"
    """The project hosting the audit dataset, where the queries run and are billed."""
    AUDIT_TABLE = "audit_table"
    """The table the org-setup log sink exports the audit logs to."""


@dataclass(frozen=True, slots=True)
class Requirement:
    target: Target
    permissions: tuple[str, ...]
    roles: tuple[str, ...]
    """Predefined roles that grant the permissions, for those who do not use the custom role."""
    needed_by: tuple[str, ...]
    purpose: str


REQUIREMENTS = {
    Target.PARENT: Requirement(
        Target.PARENT,
        READER_PERMISSIONS,
        (
            "roles/browser",
            "roles/logging.viewer",
            "roles/monitoring.viewer",
            "roles/cloudasset.viewer",
            "roles/compute.networkViewer",
            "roles/bigquery.resourceViewer",
            "roles/recommender.viewer",
        ),
        ("access", "bigquery-costs", "brief", "can", "changes", "coverage", "failures", "incident", "waste"),
        "list the projects under the parent, read their logs, metrics, IAM policies, Shared VPC host and "
        "recommendations",
    ),
    Target.PROJECT: Requirement(
        Target.PROJECT,
        ("logging.logEntries.list", "monitoring.timeSeries.list", "resourcemanager.projects.get"),
        ("roles/logging.viewer", "roles/monitoring.viewer"),
        ("failures",),
        "read the project's logs and metrics",
    ),
    Target.HOST_PROJECT: Requirement(
        Target.HOST_PROJECT,
        ("bigquery.jobs.create",),
        ("roles/bigquery.jobUser",),
        ("bigquery-costs", "changes", "coverage"),
        "run the BigQuery queries: the costs, and the audit logs with --source bigquery",
    ),
    Target.AUDIT_TABLE: Requirement(
        Target.AUDIT_TABLE,
        ("bigquery.tables.get", "bigquery.tables.getData"),
        ("roles/bigquery.dataViewer",),
        ("changes", "coverage"),
        "read the exported audit logs",
    ),
}


class CheckStatus(StrEnum):
    OK = "ok"
    MISSING = "missing"
    UNKNOWN = "unknown"
    """The permissions could not be checked: the resource is missing, or the check failed."""


@dataclass(frozen=True, slots=True)
class Check:
    requirement: Requirement
    resource: str
    missing: tuple[str, ...] = ()
    error: str | None = None

    @property
    def nothing_held(self) -> bool:
        """No permission at all: testIamPermissions answers the same for a resource that does not exist."""
        return self.error is None and len(self.missing) == len(self.requirement.permissions)

    @property
    def status(self) -> CheckStatus:
        if self.error is not None:
            return CheckStatus.UNKNOWN
        return CheckStatus.MISSING if self.missing else CheckStatus.OK


@dataclass(frozen=True, slots=True)
class DoctorReport:
    source: str
    collected_at: datetime
    checks: tuple[Check, ...]

    @property
    def ok(self) -> bool:
        return all(check.status is CheckStatus.OK for check in self.checks)


def evaluate(requirement: Requirement, resource: str, held: Iterable[str]) -> Check:
    granted = set(held)
    return Check(requirement, resource, missing=tuple(p for p in requirement.permissions if p not in granted))


def custom_role_command(organization_id: str) -> str:
    """Creates the Orbee Reader role in the organization: once, by an organization role admin."""
    return (
        f"gcloud iam roles create {CUSTOM_ROLE_ID} --organization={organization_id} "
        f'--title="{CUSTOM_ROLE_TITLE}" --description="{CUSTOM_ROLE_DESCRIPTION}" '
        f"--permissions={','.join(READER_PERMISSIONS)} --stage=GA"
    )


def grant_commands(check: Check, member: str) -> tuple[str, ...]:
    """The commands an administrator runs to grant what `check` misses; empty when nothing is missing."""
    if check.status is not CheckStatus.MISSING:
        return ()
    target, resource = check.requirement.target, check.resource
    if target is Target.PARENT:
        kind, number = resource.split("/", 1)
        if kind == "organizations":
            role = f"organizations/{number}/roles/{CUSTOM_ROLE_ID}"
            binding = f"gcloud organizations add-iam-policy-binding {number} --member={member} --role={role}"
            return (custom_role_command(number), binding)
        return tuple(
            f"gcloud resource-manager folders add-iam-policy-binding {number} --member={member} --role={role}"
            for role in check.requirement.roles
        )
    if target is Target.AUDIT_TABLE:
        project, dataset, table = resource.split(".", 2)
        role = check.requirement.roles[0]
        return (f"bq add-iam-policy-binding --member={member} --role={role} {project}:{dataset}.{table}",)
    project = resource.removeprefix("projects/")
    return tuple(
        f"gcloud projects add-iam-policy-binding {project} --member={member} --role={role}"
        for role in check.requirement.roles
    )
