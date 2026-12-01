"""Answers as plain dicts: the JSON of the CLI and the structured content of the MCP tools.

Every payload carries the answer contract: source, scope (projects), window (since, until),
collection time and completeness, next to the facts and their evidence links.
"""

from __future__ import annotations

from typing import Any

from orbee.core.access import AccessReport
from orbee.core.changes import ChangeEvent, ChangesReport
from orbee.core.coverage import CoverageReport
from orbee.core.evidence import entry_url, iam_page_url, log_entry_url
from orbee.core.failures import FailureGroup, FailuresReport
from orbee.core.permissions import DoctorReport, grant_commands


def changes(report: ChangesReport, *, compact: bool = False) -> dict[str, Any]:
    """`compact` drops what the evidence link and the project already say: container, service, entry ID."""
    payload: dict[str, Any] = {
        "source": report.source,
        "projects": sorted(report.scope.projects),
        "discovered_under": report.discovered_under,
        "filter": {"method": report.match.method, "resource": report.match.resource, "actor": report.match.actor},
        "since": report.scope.since.isoformat(),
        "until": report.scope.until.isoformat(),
        "collected_at": report.collected_at.isoformat(),
        "complete": report.complete,
        "truncated": report.truncated,
        "unreachable": [{"project_id": item.project_id, "reason": item.reason} for item in report.unreachable],
        "summary": _changes_summary(report),
        "changes": [_change_json(change, compact=compact) for change in report.changes],
    }
    return payload


def _changes_summary(report: ChangesReport) -> list[dict[str, Any]]:
    """Changes per place and method among those returned, most first: where the activity is."""
    counts: dict[tuple[str, str], int] = {}
    for change in report.changes:
        key = (change.project_id or change.container, change.method)
        counts[key] = counts.get(key, 0) + 1
    rows = [{"where": where, "method": method, "changes": count} for (where, method), count in counts.items()]
    return sorted(rows, key=lambda row: row["changes"], reverse=True)


def _change_json(change: ChangeEvent, *, compact: bool = False) -> dict[str, str | None]:
    fields = {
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
    if compact:
        for name in ("service", "log_entry_id"):
            del fields[name]
        if change.project_id is not None:
            del fields["container"]
    return fields


def failures(report: FailuresReport, *, detail: bool = True, max_groups: int | None = None) -> dict[str, Any]:
    """`detail=False` keeps the headline of each group, not its full message (tracebacks), and drops
    empty fields; `max_groups` keeps the most recent groups. The summary always counts every group.
    """
    groups = report.groups if max_groups is None else report.groups[:max_groups]
    payload: dict[str, Any] = {
        "source": report.source,
        "projects": sorted(report.scope.projects),
        "discovered_under": report.discovered_under,
        "filter": {"service": report.match.service, "kind": report.match.kind, "workload": report.match.workload},
        "since": report.scope.since.isoformat(),
        "until": report.scope.until.isoformat(),
        "collected_at": report.collected_at.isoformat(),
        "complete": report.complete,
        "unreachable": [{"project_id": item.project_id, "reason": item.reason} for item in report.unreachable],
        "truncated_projects": list(report.truncated_projects),
        "summary": _failures_summary(report),
        "groups_total": len(report.groups),
        "groups_shown": len(groups),
        "failures": [_group_json(group, detail=detail) for group in groups],
    }
    return payload


def _failures_summary(report: FailuresReport) -> list[dict[str, Any]]:
    """Groups and entries per project, product and kind, most entries first: the map before the details."""
    counts: dict[tuple[str, str, str], list[int]] = {}
    for group in report.groups:
        failure = group.latest
        key = (failure.project_id, failure.service, str(failure.kind))
        bucket = counts.setdefault(key, [0, 0])
        bucket[0] += 1
        bucket[1] += group.count
    rows = [
        {"project_id": project, "service": product, "kind": kind, "groups": groups, "entries": entries}
        for (project, product, kind), (groups, entries) in counts.items()
    ]
    return sorted(rows, key=lambda row: row["entries"], reverse=True)


def _group_json(group: FailureGroup, *, detail: bool = True) -> dict[str, object]:
    failure = group.latest
    task = failure.task
    fields: dict[str, object] = {
        "kind": failure.kind,
        "project_id": failure.project_id,
        "service": failure.service,
        "workload": failure.workload,
        "location": failure.location,
        "source_log": failure.source_log,
        "subject": failure.subject,
        "http_status": failure.http_status,
        "execution": failure.execution,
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
    if detail:
        return fields
    del fields["message"]
    return {name: value for name, value in fields.items() if value is not None and value != ""}


def coverage(report: CoverageReport) -> dict[str, Any]:
    return {
        "parent": report.parent,
        "sources": list(report.sources),
        "since": report.scope.since.isoformat(),
        "until": report.scope.until.isoformat(),
        "collected_at": report.collected_at.isoformat(),
        "complete": report.complete,
        "audit_error": report.audit_error,
        "blind_spots": len(report.blind_spots),
        "projects": [
            {
                "project_id": project.project_id,
                "display_name": project.display_name,
                "listed": project.listed,
                "last_change": project.last_change.isoformat() if project.last_change else None,
                "logs_readable": project.logs_error is None,
                "logs_error": project.logs_error,
            }
            for project in report.projects
        ],
    }


def doctor(report: DoctorReport, member: str = "MEMBER") -> dict[str, Any]:
    return {
        "source": report.source,
        "collected_at": report.collected_at.isoformat(),
        "ok": report.ok,
        "checks": [
            {
                "target": check.requirement.target,
                "resource": check.resource,
                "status": check.status,
                "needed_by": list(check.requirement.needed_by),
                "purpose": check.requirement.purpose,
                "permissions": list(check.requirement.permissions),
                "missing": list(check.missing),
                "nothing_held": check.nothing_held,
                "error": check.error,
                "fix": list(grant_commands(check, member)),
            }
            for check in report.checks
        ],
    }


def access(report: AccessReport) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "source": report.source,
        "parent": report.parent,
        "filter": {"member": report.match.member, "role": report.match.role, "resource": report.match.resource},
        "risky_only": report.risky_only,
        "internal_domains": sorted(report.internal_domains),
        "collected_at": report.collected_at.isoformat(),
        "complete": report.complete,
        "truncated": report.truncated,
        "bindings": [
            {
                "member": grant.binding.member,
                "role": grant.binding.role,
                "resource": grant.binding.resource,
                "asset_type": grant.binding.asset_type,
                "project_id": grant.binding.project_id,
                "condition": grant.binding.condition,
                "risks": [str(risk) for risk in grant.risks],
                "evidence_url": iam_page_url(grant.binding),
            }
            for grant in report.grants
        ],
    }
    return payload
