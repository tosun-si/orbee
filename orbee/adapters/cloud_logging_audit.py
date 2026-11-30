"""Admin Activity audit logs read at the source, in Cloud Logging: no sink, no dataset, no setup.

Google writes them to the `_Required` bucket of every project, folder and organization and keeps
them 400 days, free of charge. One call covers a batch of projects; the bound is the number of
entries read (`limit`), Cloud Logging bills no read.
"""

from __future__ import annotations

import itertools
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from math import ceil
from operator import attrgetter
from typing import Any

from google.api_core.exceptions import Forbidden, GoogleAPICallError, NotFound, ResourceExhausted
from google.cloud import logging
from google.cloud.audit.audit_log_pb2 import AuditLog
from google.protobuf.any_pb2 import Any as AnyProto

from orbee.adapters._errors import reason
from orbee.core.changes import NO_FILTER, NOT_CHANGES, ChangeEvent, ChangeFilter
from orbee.core.errors import InvalidScopeError, SourceUnavailableError
from orbee.core.scope import Scope

ACTIVITY_LOG = "cloudaudit.googleapis.com/activity"
_MAX_PAGE_SIZE = 1000


_FILTER_FIELDS = {
    "method": "protoPayload.methodName",
    "resource": "protoPayload.resourceName",
    "actor": "protoPayload.authenticationInfo.principalEmail",
}


def build_activity_filter(since: datetime, until: datetime, match: ChangeFilter = NO_FILTER) -> str:
    """Logging query; `:` is the case-insensitive substring match of the Logging query language."""
    narrowed = [
        f"{field}:{_quote(value)}"
        for name, field in _FILTER_FIELDS.items()
        if (value := getattr(match, name)) is not None
    ]
    return "\n".join(
        [
            f'log_id("{ACTIVITY_LOG}")',
            f'timestamp>="{_rfc3339(since)}"',
            f'timestamp<"{_rfc3339(until)}"',
            *(f'NOT protoPayload.methodName="{method}"' for method in NOT_CHANGES),
            *narrowed,
        ]
    )


def _quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


class CloudLoggingAuditEventSource:
    """Reads small batches of projects and slices of the window in parallel.

    Cloud Logging scans the containers of one call one after the other, and the entries of one
    container page after page: a filtered read over months is bound by its noisiest project. Small
    batches, time slices and many workers spread that scan; measured on an 84-project organization
    over 200 days, a rare method went from 8 minutes (50 projects per call) to under a minute.
    The read quota is 200 requests per minute per user, every page included: the slices are
    sized so that one question stays under `call_budget` calls, and a throttled read (429) is
    retried with a backoff that outlasts the one-minute quota window.
    """

    def __init__(
        self,
        client: logging.Client,
        batch_size: int = 5,
        workers: int = 32,
        slice_span: timedelta = timedelta(days=20),
        max_slices: int = 10,
        call_budget: int = 150,
        retries: int = 6,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._batch_size = batch_size
        self._workers = workers
        self._slice_span = slice_span
        self._max_slices = max_slices
        self._call_budget = call_budget
        self._retries = retries
        self._sleep = sleep

    @property
    def description(self) -> str:
        return f"Cloud Logging (Admin Activity audit logs, kept 400 days; without {', '.join(NOT_CHANGES)})"

    def list_changes(
        self, scope: Scope, limit: int, parent: str | None = None, match: ChangeFilter = NO_FILTER
    ) -> list[ChangeEvent]:
        if not scope.projects:
            raise InvalidScopeError("name at least one project, or set ORBEE_PARENT to read every project under it")
        names = [f"projects/{project}" for project in sorted(scope.projects)]
        if parent:
            names.append(parent)
        batches = [names[start : start + self._batch_size] for start in range(0, len(names), self._batch_size)]
        slices = self._slices(scope.since, scope.until, batches=len(batches))
        reads = [(batch, build_activity_filter(start, end, match)) for batch in batches for start, end in slices]
        with ThreadPoolExecutor(max_workers=self._workers) as pool:
            parts = pool.map(lambda read: self._read(read[0], read[1], limit), reads)
            entries = [entry for part in parts for entry in part]
        # The `limit` most recent of each batch and slice hold the `limit` most recent of all.
        events = sorted((to_change_event(entry) for entry in entries), key=attrgetter("timestamp"), reverse=True)
        return events[:limit]

    def last_change_per_project(self, scope: Scope) -> dict[str, datetime]:
        query = build_activity_filter(scope.since, scope.until)
        projects = sorted(scope.projects)
        with ThreadPoolExecutor(max_workers=self._workers) as pool:
            latest = pool.map(lambda project: self._read([f"projects/{project}"], query, 1), projects)
            return {project: entries[0].timestamp for project, entries in zip(projects, latest, strict=True) if entries}

    def _slices(self, since: datetime, until: datetime, batches: int) -> list[tuple[datetime, datetime]]:
        wanted = ceil((until - since) / self._slice_span)
        count = max(1, min(wanted, self._max_slices, self._call_budget // batches))
        step = (until - since) / count
        bounds = [since + step * index for index in range(count)] + [until]
        return list(itertools.pairwise(bounds))

    def _read(self, names: Sequence[str], query: str, limit: int) -> list[Any]:
        for attempt in range(self._retries + 1):
            try:
                return self._read_once(names, query, limit)
            except ResourceExhausted as exc:
                if attempt == self._retries:
                    raise SourceUnavailableError(f"Cloud Logging read quota exhausted: {reason(exc)}") from exc
                self._sleep(2**attempt)
        raise AssertionError("unreachable")

    def _read_once(self, names: Sequence[str], query: str, limit: int) -> list[Any]:
        try:
            # Entries are fetched page by page while iterating: errors surface inside list().
            return list(
                self._client.list_entries(
                    resource_names=list(names),
                    filter_=query,
                    order_by=logging.DESCENDING,
                    max_results=limit,
                    page_size=min(limit, _MAX_PAGE_SIZE),
                )
            )
        except ResourceExhausted:
            raise  # retried by _read
        except Forbidden as exc:
            raise SourceUnavailableError(
                f"no access to the audit logs of {', '.join(names)}: you need roles/logging.viewer"
            ) from exc
        except NotFound as exc:
            raise SourceUnavailableError(f"not found: {', '.join(names)}") from exc
        except GoogleAPICallError as exc:
            raise SourceUnavailableError(f"Cloud Logging read failed: {reason(exc)}") from exc


def to_change_event(entry: Any) -> ChangeEvent:
    """An Admin Activity entry (google.cloud.logging LogEntry, protoPayload as a dict) as a ChangeEvent."""
    service, method, resource_name, actor = _audit_fields(entry.payload)
    return ChangeEvent(
        timestamp=entry.timestamp,
        container=_container(entry.log_name),
        service=service or "unknown",
        method=method or "unknown",
        resource_name=resource_name or "",
        actor=actor or None,
        log_entry_id=entry.insert_id,
    )


def _audit_fields(payload: Any) -> tuple[str | None, str | None, str | None, str | None]:
    """(service, method, resource, principal) of an AuditLog payload.

    The client hands over a dict, or the raw `Any` when the AuditLog nests a request or response
    of a type it cannot decode (an IAM CreateRole, for one): that one is unpacked as an AuditLog.
    """
    if isinstance(payload, AnyProto):
        audit_log = AuditLog()
        if not payload.Unpack(audit_log):
            return None, None, None, None
        return (
            audit_log.service_name,
            audit_log.method_name,
            audit_log.resource_name,
            audit_log.authentication_info.principal_email,
        )
    if not isinstance(payload, Mapping):
        return None, None, None, None
    authentication = payload.get("authenticationInfo")
    actor = authentication.get("principalEmail") if isinstance(authentication, Mapping) else None
    return payload.get("serviceName"), payload.get("methodName"), payload.get("resourceName"), actor


def _container(log_name: str | None) -> str:
    """`organizations/1/logs/cloudaudit.googleapis.com%2Factivity` → `organizations/1`."""
    if not log_name or "/logs/" not in log_name:
        return "unknown"
    return log_name.split("/logs/", 1)[0]


def _rfc3339(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()
