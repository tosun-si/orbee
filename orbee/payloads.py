"""Answers as plain dicts: the JSON of the CLI and the structured content of the MCP tools.

Every payload carries the answer contract: source, scope (projects), window (since, until),
collection time and completeness, next to the facts and their evidence links.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from orbee.core.access import AccessReport
from orbee.core.bigquery_costs import PRICE_NOTE, BigQueryCostReport, CostlyJob, Usage
from orbee.core.brief import Brief, TeamBrief
from orbee.core.changes import ChangeEvent, ChangesReport
from orbee.core.coverage import CoverageReport
from orbee.core.effective_access import LIMITS, AccessCheck, answer
from orbee.core.evidence import entry_url, iam_page_url, log_entry_url, resource_iam_page_url
from orbee.core.failures import FailureGroup, FailuresReport
from orbee.core.incident import IncidentReport, Lead, LeadStrength, MetricsAtStart
from orbee.core.permissions import DoctorReport, grant_commands
from orbee.core.requests import Phase, ServerErrorCount, ServerErrors
from orbee.core.waste import SAVING_NOTE, Money, Recommendation, Saving, WasteReport, console_url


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
        "failures": [_group_json(group, detail=detail, counted=report.server_errors) for group in groups],
        "server_errors": server_errors(report.server_errors),
    }
    return payload


def server_errors(counted: ServerErrors | None, limit: int | None = None) -> dict[str, Any] | None:
    """The exact 5xx counts and their own contract: source, window (bounded by the metrics retention),
    projects whose metrics could not be read. None when no metrics source was read."""
    if counted is None:
        return None
    counts = counted.counts if limit is None else counted.counts[:limit]
    return {
        "source": counted.source,
        "since": counted.since.isoformat(),
        "until": counted.until.isoformat(),
        "requests": counted.total,
        "counts": [_count_json(item) for item in counts],
        "unreachable": [{"project_id": item.project_id, "reason": item.reason} for item in counted.unreachable],
    }


def _count_json(item: ServerErrorCount) -> dict[str, Any]:
    return {
        "project_id": item.project_id,
        "service": item.service,
        "location": item.location,
        "status": item.status,
        "requests": item.count,
    }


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


def _group_json(group: FailureGroup, *, detail: bool = True, counted: ServerErrors | None = None) -> dict[str, object]:
    """`requests` is the exact count of the group's 5xx from the metrics; `entries` the log entries read."""
    failure = group.latest
    task = failure.task
    requests = None
    if counted is not None and failure.http_status is not None:
        requests = counted.requests(failure.project_id, failure.workload, failure.http_status)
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
        "perimeter": failure.perimeter,
        "dag_id": task.dag_id if task else None,
        "task_id": task.task_id if task else None,
        "run": task.run if task else None,
        "try_number": task.try_number if task else None,
        "first_seen": group.first_seen.isoformat(),
        "last_seen": group.last_seen.isoformat(),
        "entries": group.count,
        "requests": requests,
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


def access_check(check: AccessCheck) -> dict[str, Any]:
    return {
        "source": check.source,
        "scope": check.scope,
        "principal": check.principal,
        "resource": check.resource,
        "permissions": list(check.permissions),
        "collected_at": check.collected_at.isoformat(),
        "verdict": str(check.verdict),
        "answer": answer(check),
        "fully_explored": check.analysis.fully_explored,
        "gaps": list(check.analysis.gaps),
        "paths": [
            {
                "role": path.role,
                "granted_on": path.granted_on,
                "inherited": check.is_inherited(path),
                "member": path.member,
                "via_groups": list(path.via_groups),
                "accesses": list(path.accesses),
                "condition": path.condition,
                "condition_met": path.condition_met,
                "evidence_url": resource_iam_page_url(path.granted_on),
            }
            for path in check.paths
        ],
        "not_checked": list(LIMITS),
    }


def _not_checked(report: IncidentReport) -> list[str]:
    """What the incident answer does not cover, given where the changes were read."""
    if report.shared_vpc_source is None:
        gaps = ["changes in projects not named in related_projects: a Shared VPC host, shared secrets or databases"]
    elif report.shared_vpc_error is not None:
        gaps = [
            f"changes in the Shared VPC host of the project ({report.shared_vpc_error}), and in projects not "
            "named in related_projects: shared secrets or databases"
        ]
    else:
        gaps = ["changes in projects not named in related_projects: shared secrets or databases"]
    if report.ancestors_error is not None:
        gaps.append(f"changes on the folders and organization above the project ({report.ancestors_error})")
    if report.metrics_source is None:
        gaps.append("metrics: requests, latency, instances, CPU, memory")
    else:
        gaps.append("metrics: CPU, memory; and requests, latency, instances of workloads other than Cloud Run services")
    gaps += [f"metrics of {error}" for error in report.metrics_errors]
    return gaps


def _incident_metrics(report: IncidentReport, max_points: int) -> dict[str, Any] | None:
    """The metrics of each Cloud Run service against the start, and the steps closest to it."""
    if report.metrics_source is None:
        return None
    start = report.first_failure
    return {
        "source": report.metrics_source,
        "rule": "before: from the first step read to the first failure logged; after: from it to the last step. "
        "requests_per_minute is the mean, latency_p95_ms the highest p95 of a step, max_instances the most "
        "instances of a step. errors_start: when the 5xx started per the metrics (steps less than 30 min apart "
        "are one run), at the step's precision; earlier than first_failure when the logs were cut or the first "
        "5xx were not logged. failing_from_first_step: the 5xx started before the steps read. points: the "
        f"steps closest to the first failure, at most {max_points} of steps_read (points_cut); before and after "
        "summarize every step read, so they can hold a value no point shows.",
        "services": [_service_metrics(item, start, max_points) for item in report.metrics_at_start()],
        "errors": list(report.metrics_errors),
    }


def _service_metrics(item: MetricsAtStart, start: datetime | None, max_points: int) -> dict[str, Any]:
    metrics = item.metrics
    points = metrics.points
    if start is not None and len(points) > max_points:
        points = tuple(
            sorted(sorted(points, key=lambda p: abs((p.at - start).total_seconds()))[:max_points], key=lambda p: p.at)
        )
    return {
        "project_id": metrics.project_id,
        "service": metrics.service,
        "since": metrics.since.isoformat(),
        "until": metrics.until.isoformat(),
        "step_seconds": int(metrics.step.total_seconds()),
        "errors_start": item.errors_start.isoformat() if item.errors_start else None,
        "failing_from_first_step": item.failing_from_first_step,
        "before": _phase(item.before),
        "after": _phase(item.after),
        "steps_read": len(metrics.points),
        "points_cut": len(points) < len(metrics.points),
        "point_fields": ["end", "requests", "5xx", "latency_p95_ms", "instances"],
        "points": [
            [point.at.isoformat(), point.requests, point.server_errors, point.latency_p95_ms, point.instances]
            for point in points
        ],
    }


def _phase(phase: Phase | None) -> dict[str, Any] | None:
    if phase is None:
        return None
    return {
        "requests_per_minute": phase.requests_per_minute,
        "server_errors": phase.server_errors,
        "latency_p95_ms": phase.latency_p95_ms,
        "max_instances": phase.max_instances,
    }


def incident(
    report: IncidentReport, *, max_leads: int = 10, max_groups: int = 20, max_timeline: int = 40, max_points: int = 60
) -> dict[str, Any]:
    """One incident for an agent: the failures, the ranked leads, a merged timeline and the access
    context, with the sources, windows and what was not checked. Leads are hypotheses, ranked by a rule.
    """
    failures_report, changes_report = report.failures, report.changes
    first, last = report.first_failure, report.last_failure
    groups = report.episode.groups if report.episode else ()
    ranked = [lead for lead in report.leads if lead.strength in (LeadStrength.STRONG, LeadStrength.POSSIBLE)]
    excluded = [lead for lead in report.leads if lead.strength is LeadStrength.EXCLUDED]
    leads = ranked[:max_leads] + excluded[:3]
    counts = {str(strength): sum(1 for lead in report.leads if lead.strength is strength) for strength in LeadStrength}
    payload: dict[str, Any] = {
        "project": report.project,
        "workload": report.workload,
        "sources": [failures_report.source]
        + ([changes_report.source] if changes_report else [])
        + ([report.metrics_source] if report.metrics_source else []),
        "failures_since": failures_report.scope.since.isoformat(),
        "changes_since": changes_report.scope.since.isoformat() if changes_report else None,
        "until": failures_report.scope.until.isoformat(),
        "collected_at": failures_report.collected_at.isoformat(),
        "complete": report.complete,
        "unreachable": [{"project_id": item.project_id, "reason": item.reason} for item in failures_report.unreachable],
        "failures_truncated": bool(failures_report.truncated_projects),
        "changes_truncated": bool(changes_report and changes_report.truncated),
        "first_failure": first.isoformat() if first else None,
        "start_uncertain": report.start_uncertain,
        "start_between": [report.earliest_in_window.isoformat(), first.isoformat()]
        if report.start_uncertain and report.earliest_in_window and first
        else None,
        "failing_at_window_start": report.failing_at_window_start,
        "last_failure": last.isoformat() if last else None,
        "episodes": [
            {
                "start": episode.start.isoformat(),
                "end": episode.end.isoformat(),
                "groups": len(episode.groups),
                "entries": sum(group.count for group in episode.groups),
                "investigated": episode is report.episode,
                "start_uncertain": report.cut_at_start(episode),
                "analyzed": leads_of_episode is not None,
                "top_lead": _top_lead(leads_of_episode or ()),
            }
            for episode, leads_of_episode in zip(
                report.episodes, report.episode_leads or ((),) * len(report.episodes), strict=True
            )
        ],
        "failures": [_group_json(group, detail=False) for group in groups[:max_groups]],
        "failure_groups_total": len(groups),
        "lead_rule": "failures more than 30 min apart are separate episodes; the 15 most recent are analyzed and carry "
        "their top_lead (an older one: call again with `at`), the latest (or "
        "the one at `at`) is detailed. Changes are read from lookback before its start to 15 min after, "
        "one lead per resource. "
        "strong: changes a failing workload <= 15 min before the start; possible: changes it earlier, changes "
        "another workload of the project <= 15 min before, or a cross-cutting change of the project (IAM, secret, "
        "network, database, API); excluded: after the start (shown: 3 closest). start_uncertain: the failures were "
        "cut and read further back without reaching a quiet period before this episode: it may have started "
        "earlier (start_between: the window's first failure "
        "and the visible start; failing_at_window_start: it may predate the window, widen since), so its "
        "changes are read from the start of the window. "
        "Leads are hypotheses to check, never causes.",
        "lead_counts": counts,
        "leads": [
            {
                "strength": str(lead.strength),
                "kind": str(lead.kind),
                "reason": lead.reason,
                "seconds_before_first_failure": round(lead.seconds_before),
                "changes_to_this_resource": lead.changes,
                "methods": list(lead.methods),
                **_change_json(lead.change, compact=True),
            }
            for lead in leads
        ],
        "timeline": _timeline(report, max_timeline),
        "access": None
        if report.access is None
        else [
            {
                "member": grant.binding.member,
                "role": grant.binding.role,
                "resource": grant.binding.resource,
                "risks": [str(risk) for risk in grant.risks],
            }
            for grant in report.access
        ],
        "access_error": report.access_error,
        "changes_read_in": list(report.changes_read_in),
        "shared_vpc_host": report.shared_vpc_host,
        "not_checked": _not_checked(report),
        "metrics": _incident_metrics(report, max_points),
    }
    if report.episode is None:
        payload["note"] = (
            "no failure in the window for the projects read: no change was read, there is no incident to explain"
        )
    return payload


def _top_lead(leads: tuple[Lead, ...]) -> dict[str, Any] | None:
    """The strongest lead of an episode, when strong or possible: enough to choose which one to detail."""
    best = next((lead for lead in leads if lead.strength in (LeadStrength.STRONG, LeadStrength.POSSIBLE)), None)
    if best is None:
        return None
    return {
        "strength": str(best.strength),
        "kind": str(best.kind),
        "reason": best.reason,
        **_change_json(best.change, compact=True),
    }


def _timeline(report: IncidentReport, limit: int) -> list[dict[str, Any]]:
    """Changes and failure starts in time order; the ones closest to the first failure when cut."""
    strengths = {lead.change.log_entry_id: str(lead.strength) for lead in report.leads}
    events: list[dict[str, Any]] = [
        {
            "at": group.first_seen.isoformat(),
            "type": "failure_start",
            "what": f"{group.latest.workload}: {group.latest.kind} {group.latest.subject}, {group.count} entries "
            f"until {group.last_seen.isoformat()}",
            "detail": group.latest.headline[:200],
        }
        for group in (report.episode.groups if report.episode else ())
    ]
    for change in report.changes.changes if report.changes else ():
        events.append(
            {
                "at": change.timestamp.isoformat(),
                "type": "change",
                "what": f"{change.method} {change.resource_name}",
                "who": change.actor,
                "lead": strengths.get(change.log_entry_id),
            }
        )
    first = report.first_failure
    if len(events) > limit and first is not None:
        events = sorted(events, key=lambda event: abs((datetime.fromisoformat(event["at"]) - first).total_seconds()))
        events = events[:limit]
    return sorted(events, key=lambda event: event["at"])


def brief(report: Brief, *, max_failures: int = 10, max_sensitive: int = 50) -> dict[str, Any]:
    """The morning brief for an agent: per team, its failures (most entries first), its changes counted
    per project and actor, and every sensitive change with its evidence. Quiet teams are counted, not listed.
    """
    failures, changes = report.failures, report.changes
    sections = [section for section in report.teams if not section.quiet]
    return {
        "sources": [failures.source, changes.source]
        + ([failures.server_errors.source] if failures.server_errors is not None else []),
        "projects": len(failures.scope.projects | changes.scope.projects),
        "discovered_under": failures.discovered_under or changes.discovered_under,
        "team": report.team,
        "since": failures.scope.since.isoformat(),
        "until": failures.scope.until.isoformat(),
        "collected_at": failures.collected_at.isoformat(),
        "complete": report.complete,
        "unreachable": sorted(
            {item.project_id: item.reason for item in (*failures.unreachable, *changes.unreachable)}.items()
        ),
        "failures_truncated_projects": list(failures.truncated_projects),
        "changes_truncated": changes.truncated,
        "server_errors_unreachable": (
            [item.project_id for item in failures.server_errors.unreachable] if failures.server_errors else None
        ),
        "sensitive_rule": "sensitive: IAM policies, service account keys, custom roles, organization policies, "
        "firewall rules, project deletion, VPC Service Controls perimeters; grouped per actor, method and "
        "resource, people first",
        "quiet_teams": [section.name for section in report.teams if section.quiet],
        "teams": [_team_brief(section, max_failures, max_sensitive, failures.server_errors) for section in sections],
    }


def _team_brief(
    section: TeamBrief, max_failures: int, max_sensitive: int, counted: ServerErrors | None = None
) -> dict[str, Any]:
    ranked = sorted(section.failures, key=lambda group: group.count, reverse=True)
    sensitive, groups = section.sensitive, section.sensitive_groups
    return {
        "team": section.name,
        "projects": list(section.projects),
        "failure_groups": len(section.failures),
        "failed_entries": section.failed_entries,
        "top_failures": [_group_json(group, detail=False, counted=counted) for group in ranked[:max_failures]],
        "requests_failed": section.requests_failed,
        "server_errors": [_count_json(item) for item in section.server_errors[:max_failures]],
        "changes": len(section.changes),
        "changes_per_project": [{"where": where, "changes": count} for where, count in section.changes_per_project()],
        "top_actors": [{"actor": actor, "changes": count} for actor, count in section.top_actors()],
        "sensitive_changes": len(sensitive),
        "sensitive_groups": len(groups),
        "sensitive": [
            {
                "actor": group.actor,
                "by_person": group.by_person,
                "method": group.method,
                "resource_name": group.resource_name,
                "times": group.count,
                "first": group.first.isoformat(),
                "last": group.latest.timestamp.isoformat(),
                "project_id": group.latest.project_id,
                "evidence_url": log_entry_url(group.latest),
            }
            for group in groups[:max_sensitive]
        ],
    }


def bigquery_costs(report: BigQueryCostReport) -> dict[str, Any]:
    return {
        "source": report.source,
        "scope": report.scope,
        "window": {"since": report.since.isoformat(), "until": report.until.isoformat()},
        "collected_at": report.collected_at.isoformat(),
        "regions": list(report.regions),
        "regions_from": report.regions_from,
        "complete": report.complete,
        "total": _usage_json(report.total),
        "projects": [_usage_json(usage) for usage in report.projects],
        "principals": [_usage_json(usage) for usage in report.principals],
        "jobs": [_costly_job_json(job) for job in report.jobs],
        "region_errors": list(report.region_errors),
        "regions_error": report.regions_error,
        "groups_cut": report.groups_cut,
        "price_note": PRICE_NOTE,
        "not_checked": list(report.not_checked),
    }


def _usage_json(usage: Usage) -> dict[str, Any]:
    return {
        "name": usage.name,
        "jobs": usage.jobs,
        "bytes_billed": usage.bytes_billed,
        "estimated_usd": usage.estimated_usd,
        "slot_hours": round(usage.slot_hours, 2),
    }


def _costly_job_json(job: CostlyJob) -> dict[str, Any]:
    return {
        "project": job.project,
        "job_id": job.job_id,
        "region": job.region,
        "principal": job.principal,
        "created": job.created.isoformat(),
        "statement_type": job.statement_type,
        "bytes_billed": job.bytes_billed,
        "estimated_usd": job.estimated_usd,
        "slot_hours": round(job.slot_hours, 2),
        "reservation": job.reservation,
        "console_url": job.console_url,
    }


WASTE_RULE = (
    "evaluated: the (project, location, recommender) read without error; nothing proposed there means the "
    "recommender looked and found nothing, after its observation period. not_read and over_budget were not "
    "read: their recommendations are missing, never zero."
)


def waste(report: WasteReport, *, max_items: int = 50, max_not_read: int = 20) -> dict[str, Any]:
    refreshed = [item.last_refresh for item in report.recommendations if item.last_refresh]
    return {
        "source": report.source,
        "scope": report.scope,
        "collected_at": report.collected_at.isoformat(),
        "as_of": max(refreshed).isoformat() if refreshed else None,
        "complete": report.complete,
        "resources_found": report.resources_found,
        "calls": report.calls,
        "evaluated": report.evaluated,
        "over_budget": report.over_budget,
        "recommendation_count": len(report.recommendations),
        "monthly_savings": [_money(money) for money in report.total],
        "by_kind": [_saving_json(saving) for saving in report.by_kind()],
        "by_project": [_saving_json(saving) for saving in report.by_project()[:20]],
        "recommendations": [_recommendation_json(report, item) for item in report.recommendations[:max_items]],
        "recommendations_cut": len(report.recommendations) > max_items,
        "not_read_count": len(report.not_read),
        "not_read": [{"target": item.target, "reason": item.reason} for item in report.not_read[:max_not_read]],
        "rule": WASTE_RULE,
        "saving_note": SAVING_NOTE,
        "not_checked": list(report.not_checked),
    }


def _money(money: Money | None) -> dict[str, Any] | None:
    return None if money is None else {"currency": money.currency, "amount": money.amount}


def _saving_json(saving: Saving) -> dict[str, Any]:
    return {
        "name": saving.name,
        "recommendations": saving.recommendations,
        "monthly_savings": [_money(money) for money in saving.monthly_savings],
    }


def _recommendation_json(report: WasteReport, item: Recommendation) -> dict[str, Any]:
    project_id = report.project_id(item.project)
    return {
        "kind": item.recommender.kind.value,
        "what": item.recommender.what,
        "project_id": project_id,
        "location": item.location,
        "resource": short_target(item.target, project_id),
        "description": item.description,
        "subtype": item.subtype,
        "priority": item.priority,
        "state": item.state,
        "monthly_saving": _money(item.monthly_saving),
        "monthly_cost": _money(item.monthly_cost),
        "last_refresh": item.last_refresh.isoformat() if item.last_refresh else None,
        "name": item.name,
        "console_url": console_url(project_id),
    }


def short_target(target: str, project_id: str) -> str:
    """`//compute.googleapis.com/projects/p/zones/z/instances/vm` → `instances/vm`; a project → `project`."""
    parts = target.removeprefix("//").split("/")
    if len(parts) == 3 and parts[1] == "projects":
        return "project"
    return "/".join(parts[-2:]) if len(parts) >= 2 else target
