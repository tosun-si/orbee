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
from orbee.core.changes import ChangesReport
from orbee.core.failures import FailuresReport
from orbee.settings import Settings


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class Services:
    list_changes: Callable[[datetime, Iterable[str], int], ChangesReport]
    list_failures: Callable[[datetime, Iterable[str], int], FailuresReport]


def gcp_services(settings: Settings) -> Services:
    @cache
    def audit_event_source():
        from google.cloud import bigquery

        from orbee.adapters.bigquery import BigQueryAuditEventSource

        return BigQueryAuditEventSource(
            bigquery.Client(project=settings.project),
            project=settings.project,
            dataset=settings.audit_dataset,
            max_bytes_billed=settings.max_bytes_billed,
        )

    @cache
    def failure_source():
        from google.cloud import logging as cloud_logging

        from orbee.adapters.cloud_logging import CloudLoggingComposerFailureSource

        return CloudLoggingComposerFailureSource(cloud_logging.Client(project=settings.project))

    return Services(
        list_changes=lambda since, projects, limit: service.list_changes(
            since, projects, limit, source=audit_event_source(), clock=utc_now
        ),
        list_failures=lambda since, projects, limit: service.list_failures(
            since, projects, limit, source=failure_source(), clock=utc_now
        ),
    )
