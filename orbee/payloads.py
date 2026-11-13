"""Answers as plain dicts: the JSON of the CLI and the structured content of the MCP tools.

Every payload carries the answer contract: source, scope (projects), window (since, until),
collection time and completeness, next to the facts and their evidence links.
"""

from __future__ import annotations

from typing import Any

from orbee.core.changes import ChangeEvent, ChangesReport
from orbee.core.evidence import entry_url, log_entry_url
from orbee.core.failures import FailureGroup, FailuresReport


def changes(report: ChangesReport) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "source": report.source,
        "projects": sorted(report.scope.projects),
        "since": report.scope.since.isoformat(),
        "until": report.scope.until.isoformat(),
        "collected_at": report.collected_at.isoformat(),
        "truncated": report.truncated,
        "changes": [_change_json(change) for change in report.changes],
    }
    return payload


def _change_json(change: ChangeEvent) -> dict[str, str | None]:
    return {
        "timestamp": change.timestamp.isoformat(),
        "container": change.container,
        "project_id": change.project_id,
        "actor": change.actor,
        "service": change.service,
        "method": change.method,
        "resource_name": change.resource_name,
        "log_entry_id": change.log_entry_id,
        "evidence_url": log_entry_url(change),
    }


def failures(report: FailuresReport) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "source": report.source,
        "projects": sorted(report.scope.projects),
        "since": report.scope.since.isoformat(),
        "until": report.scope.until.isoformat(),
        "collected_at": report.collected_at.isoformat(),
        "complete": report.complete,
        "unreachable": [{"project_id": item.project_id, "reason": item.reason} for item in report.unreachable],
        "truncated_projects": list(report.truncated_projects),
        "failures": [_group_json(group) for group in report.groups],
    }
    return payload


def _group_json(group: FailureGroup) -> dict[str, object]:
    failure = group.latest
    task = failure.task
    return {
        "kind": failure.kind,
        "project_id": failure.project_id,
        "service": failure.service,
        "workload": failure.workload,
        "location": failure.location,
        "source_log": failure.source_log,
        "dag_id": task.dag_id if task else None,
        "task_id": task.task_id if task else None,
        "run": task.run if task else None,
        "try_number": task.try_number if task else None,
        "first_seen": group.first_seen.isoformat(),
        "last_seen": group.last_seen.isoformat(),
        "entries": group.count,
        "headline": failure.headline,
        "message": failure.message,
        "log_entry_id": failure.log_entry_id,
        "evidence_url": entry_url(failure.project_id, failure.log_entry_id, failure.timestamp),
    }
