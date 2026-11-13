"""CLI output: Rich tables for people, JSON (orbee.payloads) for scripts and agents."""

from __future__ import annotations

import json
from datetime import datetime

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from orbee import payloads
from orbee.core.changes import ChangesReport
from orbee.core.failures import FailuresReport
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


def changes_json(report: ChangesReport) -> str:
    return json.dumps(payloads.changes(report), indent=2)


def failures_json(report: FailuresReport) -> str:
    return json.dumps(payloads.failures(report), indent=2)


def _header(source: str, scope: Scope, collected_at: datetime, console: Console) -> None:
    projects = ", ".join(sorted(scope.projects)) if scope.projects else "every project the source covers"
    console.print(f"[bold]Source[/]    {escape(source)}")
    console.print(f"[bold]Scope[/]     {escape(projects)}")
    console.print(f"[bold]Window[/]    {_fmt(scope.since)} → {_fmt(scope.until)} UTC")
    console.print(f"[bold]Collected[/] {_fmt(collected_at)} UTC")
    console.print()


def _fmt(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S")
