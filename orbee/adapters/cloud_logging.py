"""Cloud Composer (Airflow) errors, read from Cloud Logging at the source: nothing is copied.

Composer writes every Airflow component to Cloud Logging under the `cloud_composer_environment`
resource; task logs carry the DAG, task, run and try number as entry labels. One call per
project: Cloud Logging bills no read, so the bound is the number of entries read (`limit`).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from google.api_core.exceptions import Forbidden, GoogleAPICallError, NotFound
from google.cloud import logging

from orbee.core.errors import SourceUnavailableError
from orbee.core.failures import Failure, TaskRef

COMPOSER_LOGS = ("airflow-worker", "airflow-scheduler", "airflow-triggerer", "airflow-dag-processor-manager")
_MAX_PAGE_SIZE = 1000


def build_composer_failures_filter(since: datetime, until: datetime) -> str:
    """Logging query: errors of the Airflow components of every Composer environment of the project."""
    logs = " OR ".join(f'log_id("{log}")' for log in COMPOSER_LOGS)
    return "\n".join(
        [
            'resource.type="cloud_composer_environment"',
            "severity>=ERROR",
            f'timestamp>="{_rfc3339(since)}"',
            f'timestamp<"{_rfc3339(until)}"',
            f"({logs})",
        ]
    )


class CloudLoggingComposerFailureSource:
    def __init__(self, client: logging.Client) -> None:
        self._client = client

    @property
    def description(self) -> str:
        return f"Cloud Logging (Cloud Composer: {', '.join(COMPOSER_LOGS)}; severity >= ERROR)"

    def list_failures(self, project: str, since: datetime, until: datetime, limit: int) -> list[Failure]:
        try:
            # Entries are fetched page by page while iterating: errors surface inside list().
            entries = list(
                self._client.list_entries(
                    resource_names=[f"projects/{project}"],
                    filter_=build_composer_failures_filter(since, until),
                    order_by=logging.DESCENDING,
                    max_results=limit,
                    page_size=min(limit, _MAX_PAGE_SIZE),
                )
            )
        except Forbidden as exc:
            raise SourceUnavailableError(
                f"no access to the logs of {project}: you need roles/logging.viewer on it"
            ) from exc
        except NotFound as exc:
            raise SourceUnavailableError(f"project {project} not found") from exc
        except GoogleAPICallError as exc:
            raise SourceUnavailableError(f"Cloud Logging read on {project} failed: {exc.message}") from exc
        return [to_failure(project, entry) for entry in entries]


def to_failure(project: str, entry: Any) -> Failure:
    """A Composer log entry (google.cloud.logging LogEntry) as a Failure."""
    resource_labels = (entry.resource.labels if entry.resource else None) or {}
    labels = entry.labels or {}
    return Failure(
        timestamp=entry.timestamp,
        project_id=resource_labels.get("project_id") or project,
        service="composer",
        workload=resource_labels.get("environment_name") or "unknown",
        location=resource_labels.get("location") or "",
        source_log=entry.log_name.rsplit("/", 1)[-1] if entry.log_name else "unknown",
        message=_message(entry.payload),
        log_entry_id=entry.insert_id,
        task=_task(labels),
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


def _message(payload: Any) -> str:
    if isinstance(payload, str):
        return payload
    if isinstance(payload, Mapping):
        return str(payload.get("message") or payload)
    return "" if payload is None else str(payload)


def _rfc3339(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()
