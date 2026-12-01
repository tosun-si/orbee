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


def changes(report: ChangesReport) -> dict[str, Any]:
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
        "discovered_under": report.discovered_under,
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
