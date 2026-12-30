"""Single wiring point: binds the service functions to the GCP adapters.

Adapters are built lazily (and once): `orbee --help` or a rejected argument must not pay
for, or fail on, Google credential discovery.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path

from orbee import service
from orbee.core.access import AccessFilter, AccessReport
from orbee.core.bigquery_costs import BigQueryCostReport
from orbee.core.brief import Brief, Ownership, parse_ownership
from orbee.core.changes import ACTIVITY_TABLE, AuditSource, ChangesReport
from orbee.core.coverage import CoverageReport
from orbee.core.effective_access import AccessCheck
from orbee.core.errors import ConfigurationError
from orbee.core.failures import FailureFilter, FailuresReport
from orbee.core.incident import IncidentReport
from orbee.core.permissions import DoctorReport
from orbee.core.scope import parse_parent
from orbee.core.waste import WasteReport
from orbee.settings import SETUP_URL, Settings

CLOUD_PLATFORM = "https://www.googleapis.com/auth/cloud-platform"


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class Services:
    list_changes: Callable[..., ChangesReport]
    """(since, projects, limit, match, until=None)"""
    list_failures: Callable[[datetime, Iterable[str], int, FailureFilter], FailuresReport]
    coverage: Callable[[datetime], CoverageReport]
    doctor: Callable[[Iterable[str]], DoctorReport]
    list_access: Callable[[AccessFilter, int, bool], AccessReport]
    check_access: Callable[..., AccessCheck]
    """(principal, resource, permissions=())"""
    investigate_incident: Callable[..., IncidentReport]
    """(project, since, workload=None, lookback=timedelta(hours=1), at=None, related=())"""
    bigquery_costs: Callable[..., BigQueryCostReport]
    """(since, top=10, regions=())"""
    brief: Callable[..., Brief]
    """(since, team=None, owners=None): `owners` is a path, default ORBEE_OWNERS"""
    waste: Callable[..., WasteReport]
    """(max_calls=90, unattended=True)"""


def load_ownership(path: str | None) -> Ownership | None:
    """The ownership file at `path`, None without one."""
    if path is None:
        return None
    try:
        text = Path(path).expanduser().read_text()
    except OSError as exc:
        raise ConfigurationError(f"cannot read the ownership file {path}: {exc.strerror}") from exc
    return parse_ownership(text, path)


def gcp_services(settings: Settings, audit_source: AuditSource | None = None) -> Services:
    """`audit_source` overrides `settings.audit_source` (the --source option)."""
    on_bigquery = (audit_source or settings.audit_source) is AuditSource.BIGQUERY

    @cache
    def credentials():
        # One set of credentials for every client, its token fetched once: each client finding its
        # own, and parallel calls refreshing it each, cost a token request (and a TLS handshake) apiece.
        import google.auth
        from google.auth.exceptions import DefaultCredentialsError, RefreshError
        from google.auth.transport.requests import Request

        try:
            found, _ = google.auth.default(scopes=[CLOUD_PLATFORM])
            found.refresh(Request())
        except DefaultCredentialsError as exc:
            raise ConfigurationError(
                "no Google credentials found: run `gcloud auth application-default login`"
            ) from exc
        except RefreshError as exc:
            raise ConfigurationError(
                "the Google credentials have expired or need a new login: run `gcloud auth application-default login`"
            ) from exc
        return found

    @cache
    def logging_client():
        from google.cloud import logging as cloud_logging

        return cloud_logging.Client(project=settings.project, credentials=credentials())

    @cache
    def audit_event_source():
        if not on_bigquery:
            from orbee.adapters.cloud_logging_audit import CloudLoggingAuditEventSource

            return CloudLoggingAuditEventSource(logging_client())

        from google.cloud import bigquery

        from orbee.adapters.bigquery import BigQueryAuditEventSource

        return BigQueryAuditEventSource(
            bigquery.Client(project=settings.project, credentials=credentials()),
            project=settings.project,
            dataset=settings.audit_dataset,
            max_bytes_billed=settings.max_bytes_billed,
        )

    @cache
    def projects_client():
        from google.cloud import resourcemanager_v3

        return resourcemanager_v3.ProjectsClient(credentials=credentials())

    @cache
    def folders_client():
        from google.cloud import resourcemanager_v3

        return resourcemanager_v3.FoldersClient(credentials=credentials())

    @cache
    def organizations_client():
        from google.cloud import resourcemanager_v3

        return resourcemanager_v3.OrganizationsClient(credentials=credentials())

    @cache
    def failure_source():
        from orbee.adapters.cloud_logging import CloudLoggingFailureSource

        def iam(project: str, permissions: list[str]) -> list[str]:
            response = projects_client().test_iam_permissions(resource=f"projects/{project}", permissions=permissions)
            return list(response.permissions)

        return CloudLoggingFailureSource(logging_client(), iam)

    @cache
    def request_metrics():
        from google.cloud import monitoring_v3

        from orbee.adapters.cloud_monitoring import CloudMonitoringRequestMetrics

        return CloudMonitoringRequestMetrics(monitoring_v3.MetricServiceClient(credentials=credentials()))

    @cache
    def project_directory():

        from orbee.adapters.resource_manager import ResourceManagerProjectDirectory

        return ResourceManagerProjectDirectory(projects_client(), folders_client())

    @cache
    def permission_checker():
        from google.cloud import bigquery

        from orbee.adapters.iam import GcpPermissionChecker

        return GcpPermissionChecker(
            organizations_client(),
            folders_client(),
            projects_client(),
            bigquery.Client(project=settings.project, credentials=credentials()),
        )

    @cache
    def shared_vpc_source():
        from google.auth.transport.requests import AuthorizedSession

        from orbee.adapters.compute import ComputeSharedVpcSource

        # No quota project: the call is billed to the project asked, where Compute is on when it can
        # be a service project, not to ORBEE_PROJECT, which may not have the Compute API.
        found = credentials()
        if getattr(found, "quota_project_id", None):
            found = found.with_quota_project(None)
        return ComputeSharedVpcSource(AuthorizedSession(found).get)

    @cache
    def asset_client():
        from google.cloud import asset_v1

        # Cloud Asset needs a quota project with its API on: user credentials have none by default.
        return asset_v1.AssetServiceClient(
            credentials=credentials(), client_options={"quota_project_id": settings.project}
        )

    @cache
    def iam_policy_source():
        from orbee.adapters.cloud_asset import CloudAssetIamPolicySource

        client = asset_client()

        def projects() -> list[tuple[str, str]]:
            return [
                (project.name.removeprefix("projects/"), project.project_id)
                for project in projects_client().search_projects(query="")
            ]

        def organization_domain(parent: str) -> str | None:
            if not parent.startswith("organizations/"):
                return None
            return organizations_client().get_organization(name=parent).display_name

        return CloudAssetIamPolicySource(client.search_all_iam_policies, projects, organization_domain)

    @cache
    def bigquery_jobs_source():
        from google.cloud import bigquery

        from orbee.adapters.bigquery_jobs import BigQueryJobsSource

        return BigQueryJobsSource(
            bigquery.Client(project=settings.project, credentials=credentials()), settings.max_bytes_billed
        )

    @cache
    def dataset_locations():
        from orbee.adapters.bigquery_jobs import CloudAssetDatasetLocations

        return CloudAssetDatasetLocations(asset_client().search_all_resources)

    @cache
    def resource_inventory():
        from orbee.adapters.recommender import CloudAssetResourceInventory

        return CloudAssetResourceInventory(asset_client().search_all_resources)

    @cache
    def recommendation_source():
        from google.auth.transport.requests import AuthorizedSession

        from orbee.adapters.recommender import RecommenderApiSource

        # The Recommender API needs to be on only in the quota project, not in the projects read.
        session = AuthorizedSession(credentials())
        session.headers["x-goog-user-project"] = settings.project
        return RecommenderApiSource(session.get, settings.project)

    @cache
    def access_analyzer():
        from orbee.adapters.policy_analyzer import PolicyAnalyzerAccessSource

        return PolicyAnalyzerAccessSource(asset_client().analyze_iam_policy)

    parent = parse_parent(settings.parent) if settings.parent else None
    internal_domains = [domain.strip() for domain in (settings.internal_domains or "").split(",") if domain.strip()]

    def required_parent() -> str:
        if parent is None:
            raise ConfigurationError(
                "ORBEE_PARENT is not set: the organization or folder to cover, e.g. "
                f"ORBEE_PARENT=organizations/123456789012. Setup: {SETUP_URL}"
            )
        return parent

    return Services(
        # The BigQuery table covers the whole parent in one query; Cloud Logging is read project by project.
        list_changes=lambda since, projects, limit, match, until=None: service.list_changes(
            since,
            projects,
            limit,
            match=match,
            until=until,
            source=audit_event_source(),
            clock=utc_now,
            directory=project_directory() if parent and not on_bigquery else None,
            parent=parent,
            logs=None if on_bigquery else failure_source(),
        ),
        list_failures=lambda since, projects, limit, match: service.list_failures(
            since,
            projects,
            limit,
            match=match,
            source=failure_source(),
            clock=utc_now,
            directory=project_directory() if parent else None,
            parent=parent,
            metrics=request_metrics(),
        ),
        coverage=lambda since: service.coverage(
            required_parent(),
            since,
            directory=project_directory(),
            audit=audit_event_source(),
            logs=failure_source(),
            clock=utc_now,
        ),
        doctor=lambda projects: service.doctor(
            parent=None if projects else parent,
            projects=projects,
            # bigquery-costs runs its queries there, whatever the audit source.
            host_project=settings.project,
            audit_table=f"{settings.project}.{settings.audit_dataset}.{ACTIVITY_TABLE}" if on_bigquery else None,
            checker=permission_checker(),
            clock=utc_now,
        ),
        list_access=lambda match, limit, risky_only: service.list_access(
            required_parent(),
            match,
            limit,
            risky_only,
            source=iam_policy_source(),
            clock=utc_now,
            internal_domains=internal_domains,
        ),
        check_access=lambda principal, resource, permissions=(): service.check_access(
            required_parent(),
            principal,
            resource,
            permissions,
            analyzer=access_analyzer(),
            clock=utc_now,
        ),
        investigate_incident=lambda project, since, workload=None, lookback=timedelta(hours=1), at=None, related=(): (
            service.investigate_incident(
                project,
                since,
                workload,
                lookback,
                at,
                related=related,
                directory=project_directory(),
                failure_source=failure_source(),
                audit=audit_event_source(),
                clock=utc_now,
                iam=iam_policy_source() if parent else None,
                parent=parent,
                logs=None if on_bigquery else failure_source(),
                metrics=request_metrics(),
                network=shared_vpc_source(),
            )
        ),
        bigquery_costs=lambda since, top=10, regions=(): service.bigquery_costs(
            required_parent(),
            since,
            top,
            regions,
            jobs=bigquery_jobs_source(),
            locations=dataset_locations(),
            clock=utc_now,
        ),
        brief=lambda since, team=None, owners=None: service.brief(
            since,
            load_ownership(owners or settings.owners),
            team,
            failure_source=failure_source(),
            audit=audit_event_source(),
            clock=utc_now,
            directory=project_directory() if parent else None,
            parent=parent,
            logs=None if on_bigquery else failure_source(),
            audit_per_project=not on_bigquery,
            metrics=request_metrics(),
        ),
        waste=lambda max_calls=90, unattended=True: service.waste(
            required_parent(),
            max_calls,
            unattended,
            inventory=resource_inventory(),
            source=recommendation_source(),
            clock=utc_now,
        ),
    )
