"""CLI output: Rich tables for people, JSON for scripts and agents."""

from __future__ import annotations

import json
from datetime import datetime

from rich.console import Console
from rich.table import Table

from orbee.core.changes import ChangeEvent, ChangesReport
from orbee.core.evidence import log_entry_url


def changes_table(report: ChangesReport, console: Console) -> None:
    scope = report.scope
    projects = ", ".join(sorted(scope.projects)) if scope.projects else "every project the source covers"
    console.print(f"[bold]Source[/]    {report.source}")
    console.print(f"[bold]Scope[/]     {projects}")
    console.print(f"[bold]Window[/]    {_fmt(scope.since)} → {_fmt(scope.until)} UTC")
    console.print(f"[bold]Collected[/] {_fmt(report.collected_at)} UTC")
    console.print()

    if not report.changes:
        console.print("No change recorded by the source in this window.")
        return

    table = Table()
    for column in ("Time (UTC)", "Where", "Actor", "Method", "Resource"):
        table.add_column(column, overflow="fold")
    for change in report.changes:
        table.add_row(
            _fmt(change.timestamp),
            change.project_id or change.container,
            change.actor or "[dim]unknown[/]",
            change.method,
            change.resource_name,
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


def _fmt(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S")
