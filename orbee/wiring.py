"""Single wiring point: binds the service functions to the GCP adapters.

Adapters are built lazily (and once): `orbee --help` or a rejected argument must not pay
for, or fail on, Google credential discovery.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache

from orbee import service
from orbee.core.changes import ACTIVITY_TABLE, AuditSource, ChangeFilter, ChangesReport
from orbee.core.coverage import CoverageReport
from orbee.core.errors import ConfigurationError
from orbee.core.failures import FailuresReport
from orbee.core.permissions import DoctorReport
from orbee.core.scope import parse_parent
from orbee.settings import Settings


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class Services:
    list_changes: Callable[[datetime, Iterable[str], int, ChangeFilter], ChangesReport]
    list_failures: Callable[[datetime, Iterable[str], int], FailuresReport]
    coverage: Callable[[datetime], CoverageReport]
    doctor: Callable[[Iterable[str]], DoctorReport]


def gcp_services(settings: Settings, audit_source: AuditSource | None = None) -> Services:
    """`audit_source` overrides `settings.audit_source` (the --source option)."""
    on_bigquery = (audit_source or settings.audit_source) is AuditSource.BIGQUERY

    @cache
    def logging_client():
        from google.cloud import logging as cloud_logging

        return cloud_logging.Client(project=settings.project)

    @cache
    def audit_event_source():
        if not on_bigquery:
            from orbee.adapters.cloud_logging_audit import CloudLoggingAuditEventSource

            return CloudLoggingAuditEventSource(logging_client())

        from google.cloud import bigquery

        from orbee.adapters.bigquery import BigQueryAuditEventSource

        return BigQueryAuditEventSource(
            bigquery.Client(project=settings.project),
            project=settings.project,
            dataset=settings.audit_dataset,
            max_bytes_billed=settings.max_bytes_billed,
        )

    @cache
    def projects_client():
        from google.cloud import resourcemanager_v3

        return resourcemanager_v3.ProjectsClient()

    @cache
    def failure_source():
        from orbee.adapters.cloud_logging import CloudLoggingFailureSource

        def iam(project: str, permissions: list[str]) -> list[str]:
            response = projects_client().test_iam_permissions(resource=f"projects/{project}", permissions=permissions)
            return list(response.permissions)

        return CloudLoggingFailureSource(logging_client(), iam)

    @cache
    def project_directory():
        from google.cloud import resourcemanager_v3

        from orbee.adapters.resource_manager import ResourceManagerProjectDirectory

        return ResourceManagerProjectDirectory(projects_client(), resourcemanager_v3.FoldersClient())

    @cache
    def permission_checker():
        from google.cloud import bigquery, resourcemanager_v3

        from orbee.adapters.iam import GcpPermissionChecker

        return GcpPermissionChecker(
            resourcemanager_v3.OrganizationsClient(),
            resourcemanager_v3.FoldersClient(),
            projects_client(),
            bigquery.Client(project=settings.project),
        )

    parent = parse_parent(settings.parent) if settings.parent else None

    def required_parent() -> str:
        if parent is None:
            raise ConfigurationError(
                "ORBEE_PARENT is not set: the organization or folder to cover (see .envrc.example)"
            )
        return parent

    return Services(
        # The BigQuery table covers the whole parent in one query; Cloud Logging is read project by project.
        list_changes=lambda since, projects, limit, match: service.list_changes(
            since,
            projects,
            limit,
            match=match,
            source=audit_event_source(),
            clock=utc_now,
            directory=project_directory() if parent and not on_bigquery else None,
            parent=parent,
            logs=None if on_bigquery else failure_source(),
        ),
        list_failures=lambda since, projects, limit: service.list_failures(
            since,
            projects,
            limit,
            source=failure_source(),
            clock=utc_now,
            directory=project_directory() if parent else None,
            parent=parent,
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
            host_project=settings.project if on_bigquery else None,
            audit_table=f"{settings.project}.{settings.audit_dataset}.{ACTIVITY_TABLE}" if on_bigquery else None,
            checker=permission_checker(),
            clock=utc_now,
        ),
    )
