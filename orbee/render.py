"""CLI output: Rich tables for people, JSON for scripts and agents."""

from __future__ import annotations

import json
from datetime import datetime

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from orbee.core.changes import ChangeEvent, ChangesReport
from orbee.core.evidence import entry_url, log_entry_url
from orbee.core.failures import FailureGroup, FailuresReport
from orbee.core.scope import Scope

_HEADLINE_WIDTH = 160


def changes_table(report: ChangesReport, console: Console) -> None:
    _header(report.source, report.scope, report.collected_at, console)

    if not report.changes:
        console.print("No change recorded by the source in this window.")
        return

    table = Table()
    for column in ("Time (UTC)", "Where", "Actor", "Method", "Resource"):
        table.add_column(column, overflow="fold")
    for change in report.changes:
        table.add_row(
            _fmt(change.timestamp),
            escape(change.project_id or change.container),
            escape(change.actor) if change.actor else "[dim]unknown[/]",
            escape(change.method),
            escape(change.resource_name),
        )
    console.print(table)

    if report.truncated:
        console.print(
            f"[yellow]Showing the {len(report.changes)} most recent changes only:[/] "
            "narrow --since or --project, or raise --limit."
        )


def changes_json(report: ChangesReport) -> str:
    payload = {
        "source": report.source,
        "projects": sorted(report.scope.projects),
        "since": report.scope.since.isoformat(),
        "until": report.scope.until.isoformat(),
        "collected_at": report.collected_at.isoformat(),
        "truncated": report.truncated,
        "changes": [_change_json(change) for change in report.changes],
    }
    return json.dumps(payload, indent=2)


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


def failures_table(report: FailuresReport, console: Console) -> None:
    _header(report.source, report.scope, report.collected_at, console)
    for item in report.unreachable:
        reason = f"{escape(item.project_id)}: {escape(item.reason)}"
        console.print(f"[red]Unreachable[/] {reason} [dim](failures unknown, not absent)[/]")
    if report.unreachable:
        console.print()

    if not report.groups:
        console.print("No error logged by the source in this window for the projects it could read.")
    else:
        table = Table()
        for column in ("Last seen (UTC)", "Where", "What", "Entries", "Error"):
            table.add_column(column, overflow="fold")
        for group in report.groups:
            failure = group.latest
            task = failure.task
            what = escape(
                f"{failure.kind}: {task.dag_id}.{task.task_id}" if task else f"{failure.kind}: {failure.source_log}"
            )
            if task and task.run:
                what += f"\n[dim]{escape(task.run)}[/]"
            table.add_row(
                _fmt(group.last_seen),
                f"{escape(failure.project_id)}\n[dim]{escape(failure.workload)}[/]",
                what,
                str(group.count),
                escape(failure.headline[:_HEADLINE_WIDTH]),
            )
        console.print(table)

    if report.truncated_projects:
        console.print(
            f"[yellow]Error entries cut at --limit for {', '.join(report.truncated_projects)}:[/] "
            "older failures may be missing; narrow --since or raise --limit."
        )


def failures_json(report: FailuresReport) -> str:
    payload = {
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
    return json.dumps(payload, indent=2)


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


def _header(source: str, scope: Scope, collected_at: datetime, console: Console) -> None:
    projects = ", ".join(sorted(scope.projects)) if scope.projects else "every project the source covers"
    console.print(f"[bold]Source[/]    {escape(source)}")
    console.print(f"[bold]Scope[/]     {escape(projects)}")
    console.print(f"[bold]Window[/]    {_fmt(scope.since)} → {_fmt(scope.until)} UTC")
    console.print(f"[bold]Collected[/] {_fmt(collected_at)} UTC")
    console.print()


def _fmt(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S")
