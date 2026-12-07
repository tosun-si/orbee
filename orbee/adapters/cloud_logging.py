"""Workload errors read from Cloud Logging at the source, nothing copied: Cloud Run, Cloud Composer,
BigQuery, and the requests VPC Service Controls refused.

One call covers every product and a batch of projects. Cloud Run writes 5xx request logs at ERROR,
and its container failures (crash, memory limit, startup probe) to `run.googleapis.com/varlog/system`;
Composer writes every Airflow component, task logs labelled with the DAG, task, run and try.
BigQuery writes a Data Access audit entry at ERROR for a job that fails (`jobservice.jobcompleted`)
or is refused when submitted (`JobService.InsertJob`); these logs are on by default.
A request a service perimeter refuses is written to the Policy Denied audit log at ERROR, always on;
the dry-run entries, refused by nothing, are left out.
Cloud Logging bills no read: the bound is the number of entries read (`limit`).
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote, urlsplit

from google.api_core.exceptions import Forbidden, GoogleAPICallError, NotFound, ResourceExhausted
from google.cloud import logging

from orbee.adapters._audit_log import audit_fields
from orbee.adapters._errors import reason
from orbee.core.errors import SourceUnavailableError
from orbee.core.failures import (
    BIGQUERY,
    CLOUD_RUN,
    COMPOSER,
    VPC_SC,
    Failure,
    FailureKind,
    FailureRead,
    TaskRef,
    UnreachableProject,
    cloud_run_kind,
    composer_kind,
)

COMPOSER_LOGS = ("airflow-worker", "airflow-scheduler", "airflow-triggerer", "airflow-dag-processor-manager")
_COMPOSER_RESOURCE = "cloud_composer_environment"
_CLOUD_RUN_RESOURCES = ("cloud_run_revision", "cloud_run_job")
_EXECUTION_LABEL = "run.googleapis.com/execution_name"
_DATA_ACCESS_LOG = "cloudaudit.googleapis.com/data_access"
_BIGQUERY_RESOURCES = ("bigquery_resource", "bigquery_project")
_BIGQUERY_JOB_METHODS = ("jobservice.jobcompleted", "google.cloud.bigquery.v2.JobService.InsertJob")
"""The entries of a failed job. `jobservice.getqueryresults` repeats each failure of a query: left out."""
_POLICY_DENIED_LOG = "cloudaudit.googleapis.com/policy"
_VPC_SC_METADATA = "type.googleapis.com/google.cloud.audit.VpcServiceControlAuditMetadata"
_MAX_PAGE_SIZE = 1000
_LIST_PERMISSION = "logging.logEntries.list"

IamTester = Callable[[str, list[str]], list[str]]
"""(project, permissions) → the permissions the caller holds on the project."""


_WORKLOAD_FIELDS = (
    "resource.labels.service_name",
    "resource.labels.job_name",
    "resource.labels.environment_name",
    "protoPayload.authenticationInfo.principalEmail",
)
"""Where the workload of a failure is named: a Cloud Run service or job, a Composer environment, a
BigQuery principal (the workload of a BigQuery failure)."""


def _product_clauses() -> dict[str, str]:
    """The entries of each product, as one Logging clause."""
    composer_logs = " OR ".join(f'log_id("{log}")' for log in COMPOSER_LOGS)
    cloud_run = " OR ".join(f'resource.type="{resource}"' for resource in _CLOUD_RUN_RESOURCES)
    bigquery = " OR ".join(f'resource.type="{resource}"' for resource in _BIGQUERY_RESOURCES)
    jobs = " OR ".join(f'protoPayload.methodName="{method}"' for method in _BIGQUERY_JOB_METHODS)
    return {
        COMPOSER: f'(resource.type="{_COMPOSER_RESOURCE}" AND ({composer_logs}))',
        CLOUD_RUN: f"({cloud_run})",
        BIGQUERY: f'(log_id("{_DATA_ACCESS_LOG}") AND ({bigquery}) AND ({jobs}))',
        VPC_SC: f'(log_id("{_POLICY_DENIED_LOG}") AND protoPayload.metadata."@type"="{_VPC_SC_METADATA}"'
        " AND NOT protoPayload.metadata.dryRun=true)",
    }


def build_failures_filter(
    since: datetime, until: datetime, workload: str | None = None, service: str | None = None
) -> str:
    """Logging query: errors of Cloud Run services and jobs, of the Airflow components of Composer, of
    BigQuery jobs, and the requests a service perimeter refused. With `service`, only the entries of
    that product; with `workload`, only those of workloads whose name contains it (`:`, any case).
    Both narrow at the source, before the limit: a busy product cannot push the others out."""
    clauses = _product_clauses()
    products = " OR ".join([clauses[service]] if service else clauses.values())
    return "\n".join(
        [
            "severity>=ERROR",
            f'timestamp>="{_rfc3339(since)}"',
            f'timestamp<"{_rfc3339(until)}"',
            f"({products})",
            *([f"({' OR '.join(f'{field}:{_quote(workload)}' for field in _WORKLOAD_FIELDS)})"] if workload else []),
        ]
    )


def _quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


class CloudLoggingFailureSource:
    """Reads the projects in batches: one Cloud Logging call covers up to `batch_size` projects, and
    `batch_workers` batches are read at once.

    Access is checked first with testIamPermissions, which is fast and spends no Logging quota.
    When a batch read hits the limit, the noisiest project keeps its entries and is reported as
    truncated, and the batch is read again without it: one noisy service cannot hide the others.
    A read refused by the Logging quota is retried with a growing wait before its projects are
    reported unreachable.
    """

    def __init__(
        self,
        client: logging.Client,
        iam: IamTester,
        batch_size: int = 20,
        max_rounds: int = 5,
        workers: int = 8,
        batch_workers: int = 4,
        retries: int = 5,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._iam = iam
        self._batch_size = batch_size
        self._max_rounds = max_rounds
        self._workers = workers
        self._batch_workers = batch_workers
        self._retries = retries
        self._sleep = sleep

    @property
    def description(self) -> str:
        return (
            "Cloud Logging (Cloud Run services and jobs; Cloud Composer Airflow components; "
            "BigQuery jobs; VPC Service Controls denials; severity >= ERROR)"
        )

    def unreadable(self, projects: Sequence[str]) -> dict[str, str]:
        with ThreadPoolExecutor(max_workers=self._workers) as pool:
            reasons = dict(zip(projects, pool.map(self._access_error, projects), strict=True))
        return {project: reason for project, reason in reasons.items() if reason is not None}

    def read_failures(
        self,
        projects: Sequence[str],
        since: datetime,
        until: datetime,
        limit: int,
        workload: str | None = None,
        service: str | None = None,
    ) -> FailureRead:
        unreachable = self.unreadable(projects)
        readable = [project for project in projects if project not in unreachable]
        query = build_failures_filter(since, until, workload, service)
        batches = [readable[start : start + self._batch_size] for start in range(0, len(readable), self._batch_size)]

        def read(batch: list[str]) -> tuple[list[Failure], list[str]] | SourceUnavailableError:
            try:
                return self._read_batch(batch, query, limit)
            except SourceUnavailableError as exc:
                return exc

        failures: list[Failure] = []
        truncated: list[str] = []
        with ThreadPoolExecutor(max_workers=self._batch_workers) as pool:
            for batch, result in zip(batches, pool.map(read, batches), strict=True):
                if isinstance(result, SourceUnavailableError):
                    unreachable.update(dict.fromkeys(batch, str(result)))
                    continue
                failures += result[0]
                truncated += result[1]
        return FailureRead(
            failures=tuple(failures),
            unreachable=tuple(UnreachableProject(project, reason) for project, reason in sorted(unreachable.items())),
            truncated_projects=tuple(sorted(truncated)),
        )

    def earliest_failure(
        self, project: str, since: datetime, until: datetime, workload: str | None = None
    ) -> datetime | None:
        entries = self._read([project], build_failures_filter(since, until, workload), 1, logging.ASCENDING)
        return entries[0].timestamp if entries else None

    def _read_batch(self, projects: list[str], query: str, limit: int) -> tuple[list[Failure], list[str]]:
        pending, kept, truncated = list(projects), [], []
        for round_number in range(1, self._max_rounds + 1):
            # One extra entry tells a complete read from a cut one.
            failures = [to_failure(entry) for entry in _one_per_job(self._read(pending, query, limit + 1))]
            if len(failures) <= limit:
                return kept + failures, truncated
            if round_number == self._max_rounds or len(pending) == 1:
                return kept + failures[:limit], truncated + pending
            noisiest = Counter(failure.project_id for failure in failures).most_common(1)[0][0]
            kept += [failure for failure in failures[:limit] if failure.project_id == noisiest]
            truncated.append(noisiest)
            pending.remove(noisiest)
        return kept, truncated + pending

    def _access_error(self, project: str) -> str | None:
        try:
            granted = self._iam(project, [_LIST_PERMISSION])
        except Forbidden:
            granted = []
        except NotFound:
            return f"project {project} not found"
        except GoogleAPICallError as exc:
            return f"checking access to the logs of {project} failed: {reason(exc)}"
        if _LIST_PERMISSION not in granted:
            return f"no access to the logs of {project}: you need roles/logging.viewer on it"
        return None

    def _read(self, projects: Sequence[str], query: str, limit: int, order: str = logging.DESCENDING) -> list[Any]:
        for attempt in range(self._retries + 1):
            try:
                return self._read_once(projects, query, limit, order)
            except ResourceExhausted as exc:
                if attempt == self._retries:
                    raise SourceUnavailableError(f"Cloud Logging read quota exhausted: {reason(exc)}") from exc
                self._sleep(2**attempt)
        raise AssertionError("unreachable")

    def _read_once(self, projects: Sequence[str], query: str, limit: int, order: str) -> list[Any]:
        names = ", ".join(projects)
        try:
            # Entries are fetched page by page while iterating: errors surface inside list().
            return list(
                self._client.list_entries(
                    resource_names=[f"projects/{project}" for project in projects],
                    filter_=query,
                    order_by=order,
                    max_results=limit,
                    page_size=min(limit, _MAX_PAGE_SIZE),
                )
            )
        except ResourceExhausted:
            raise  # retried by _read
        except Forbidden as exc:
            raise SourceUnavailableError(f"no access to the logs of {names}: you need roles/logging.viewer") from exc
        except NotFound as exc:
            raise SourceUnavailableError(f"not found: {names}") from exc
        except GoogleAPICallError as exc:
            raise SourceUnavailableError(f"Cloud Logging read failed: {reason(exc)}") from exc


def to_failure(entry: Any) -> Failure:
    """A Cloud Run, Composer, BigQuery or VPC Service Controls entry (google.cloud.logging LogEntry) as a Failure."""
    project = _resource_labels(entry).get("project_id") or _log_project(entry.log_name)
    if _log_id(entry.log_name) == _POLICY_DENIED_LOG:
        return _vpc_sc_failure(project, entry)
    resource_type = entry.resource.type if entry.resource else ""
    if resource_type == _COMPOSER_RESOURCE:
        return _composer_failure(project, entry)
    if resource_type in _BIGQUERY_RESOURCES:
        return _bigquery_failure(project, entry)
    return _cloud_run_failure(project, entry)


def _bigquery_failure(project: str, entry: Any) -> Failure:
    fields = audit_fields(entry.payload)
    return Failure(
        timestamp=entry.timestamp,
        project_id=project,
        service=BIGQUERY,
        workload=fields.actor or "unknown",
        location="",
        source_log=_log_id(entry.log_name),
        kind=FailureKind.JOB,
        message=fields.status_message or f"{fields.method or 'job'} failed (code {fields.status_code})",
        log_entry_id=entry.insert_id,
    )


def _vpc_sc_failure(project: str, entry: Any) -> Failure:
    """`NO_MATCHING_ACCESS_LEVEL: bigquery.googleapis.com ...InsertJob`, then the resource and the caller."""
    fields = audit_fields(entry.payload)
    metadata = fields.metadata
    violation = metadata.get("violationReason") or "refused"
    call = " ".join(part for part in (fields.service, fields.method) if part) or "a request"
    target = fields.resource or ", ".join(metadata.get("resourceNames") or ())
    details = [f"on {target}" if target else "", f"from {fields.caller_ip}" if fields.caller_ip else ""]
    return Failure(
        timestamp=entry.timestamp,
        project_id=project,
        service=VPC_SC,
        workload=fields.actor or "unknown",
        location="",
        source_log=_POLICY_DENIED_LOG,
        kind=FailureKind.DENIED,
        message="\n".join([f"{violation}: {call}", *(detail for detail in details if detail)]),
        log_entry_id=entry.insert_id,
        perimeter=_perimeter(metadata),
    )


def _perimeter(metadata: Mapping[str, Any]) -> str | None:
    """`accessPolicies/1/servicePerimeters/data` → `data`: the perimeter of the policy, else of a violation."""
    policy = metadata.get("securityPolicyInfo")
    names = [policy.get("servicePerimeterName")] if isinstance(policy, Mapping) else []
    for key in ("ingressViolations", "egressViolations"):
        names += [item.get("servicePerimeter") for item in metadata.get(key) or () if isinstance(item, Mapping)]
    name = next((name for name in names if name), None)
    return name.rsplit("/", 1)[-1] if name else None


def _one_per_job(entries: list[Any]) -> list[Any]:
    """A job can fail in both BigQuery audit formats (InsertJob and jobcompleted): keep its first entry."""
    seen: set[str] = set()
    kept = []
    for entry in entries:
        job = _bigquery_job(entry)
        if job is not None:
            if job in seen:
                continue
            seen.add(job)
        kept.append(entry)
    return kept


def _bigquery_job(entry: Any) -> str | None:
    """`projects/p/jobs/abc` of a BigQuery job entry, None for any other entry."""
    if entry.resource is None or entry.resource.type not in _BIGQUERY_RESOURCES:
        return None
    resource = audit_fields(entry.payload).resource or ""
    return resource if "/jobs/" in resource else None


def _composer_failure(project: str, entry: Any) -> Failure:
    resource_labels = _resource_labels(entry)
    source_log = _log_id(entry.log_name)
    message = _message(entry.payload)
    task = _task(entry.labels or {})
    return Failure(
        timestamp=entry.timestamp,
        project_id=project,
        service=COMPOSER,
        workload=resource_labels.get("environment_name") or "unknown",
        location=resource_labels.get("location") or "",
        source_log=source_log,
        kind=composer_kind(task, source_log, message),
        message=message,
        log_entry_id=entry.insert_id,
        task=task,
    )


def _cloud_run_failure(project: str, entry: Any) -> Failure:
    resource_labels = _resource_labels(entry)
    source_log = _log_id(entry.log_name)
    execution = (entry.labels or {}).get(_EXECUTION_LABEL)
    request = entry.http_request or {}
    status = request.get("status")
    request_line = _request_line(request) if status else ""
    message = "\n".join(part for part in (request_line, _message(entry.payload)) if part)
    return Failure(
        timestamp=entry.timestamp,
        project_id=project,
        service=CLOUD_RUN,
        workload=resource_labels.get("service_name") or resource_labels.get("job_name") or "unknown",
        location=resource_labels.get("location") or "",
        source_log=source_log,
        kind=cloud_run_kind(source_log, execution),
        message=message,
        log_entry_id=entry.insert_id,
        execution=execution,
        http_status=int(status) if status else None,
    )


def _task(labels: Mapping[str, str]) -> TaskRef | None:
    dag_id, task_id = labels.get("workflow"), labels.get("task-id")
    if not dag_id or not task_id:
        return None
    try_number = labels.get("try-number", "")
    return TaskRef(
        dag_id=dag_id,
        task_id=task_id,
        run=labels.get("run-id") or labels.get("execution-date"),
        try_number=int(try_number) if try_number.isdigit() else None,
    )


def _request_line(request: Mapping[str, Any]) -> str:
    """`HTTP 503 GET /orders/12`: the path without host and query string, which may carry secrets."""
    path = urlsplit(request.get("requestUrl") or "").path or "/"
    return f"HTTP {request['status']} {request.get('requestMethod') or ''} {path}".replace("  ", " ")


def _resource_labels(entry: Any) -> Mapping[str, str]:
    return (entry.resource.labels if entry.resource else None) or {}


def _log_project(log_name: str | None) -> str:
    """`projects/p/logs/...` → `p`."""
    parts = (log_name or "").split("/")
    return parts[1] if len(parts) > 2 and parts[0] == "projects" else "unknown"


def _log_id(log_name: str | None) -> str:
    """`projects/p/logs/run.googleapis.com%2Frequests` → `run.googleapis.com/requests`."""
    if not log_name or "/logs/" not in log_name:
        return "unknown"
    return unquote(log_name.split("/logs/", 1)[1])


def _message(payload: Any) -> str:
    if isinstance(payload, str):
        return payload
    if isinstance(payload, Mapping):
        # Audit logs (a job execution that failed) carry their message in status.message.
        status = payload.get("status")
        status_message = status.get("message") if isinstance(status, Mapping) else None
        return str(payload.get("message") or payload.get("msg") or status_message or dict(payload))
    return "" if payload is None else str(payload)


def _rfc3339(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()
