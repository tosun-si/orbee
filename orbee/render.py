"""CLI output: Rich tables for people, JSON (orbee.payloads) for scripts and agents."""

from __future__ import annotations

import json
from datetime import datetime

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from orbee import payloads
from orbee.core.access import AccessReport
from orbee.core.bigquery_costs import PRICE_NOTE, BigQueryCostReport, Usage, format_bytes
from orbee.core.brief import Brief
from orbee.core.changes import ChangesReport
from orbee.core.coverage import CoverageReport
from orbee.core.effective_access import LIMITS, AccessCheck, Verdict, answer, short_resource
from orbee.core.failures import FailuresReport, UnreachableProject
from orbee.core.incident import IncidentReport, LeadStrength, MetricsAtStart
from orbee.core.permissions import CheckStatus, DoctorReport, grant_commands
from orbee.core.requests import Phase, ServerErrors
from orbee.core.scope import Scope
from orbee.core.waste import SAVING_NOTE, Money, WasteReport, console_url

_HEADLINE_WIDTH = 160


def changes_table(report: ChangesReport, console: Console) -> None:
    projects = None
    if report.discovered_under:
        projects = f"{report.discovered_under} and every active project under it ({len(report.scope.projects)})"
    _header(report.source, report.scope, report.collected_at, console, projects=projects)
    if not report.match.is_empty:
        narrowed = {"method": report.match.method, "resource": report.match.resource, "actor": report.match.actor}
        shown = ", ".join(f"{name} contains {value!r}" for name, value in narrowed.items() if value is not None)
        console.print(f"[bold]Filter[/]    {escape(shown)}")
    _unreachable(report.unreachable, "changes", console)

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
    projects = None
    if report.discovered_under:
        projects = f"every active project under {report.discovered_under} ({len(report.scope.projects)})"
    _header(report.source, report.scope, report.collected_at, console, projects=projects)
    _unreachable(report.unreachable, "failures", console)

    if not report.groups:
        console.print("No error logged by the source in this window for the projects it could read.")
    else:
        table = Table()
        for column in ("Last seen (UTC)", "Where", "What", "Entries", "Error"):
            table.add_column(column, overflow="fold")
        for group in report.groups:
            failure = group.latest
            task = failure.task
            what = escape(f"{failure.kind}: {failure.subject}")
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
    if report.server_errors is not None:
        console.print()
        _server_errors_table(report.server_errors, report, console)


def _server_errors_table(counted: ServerErrors, report: FailuresReport, console: Console) -> None:
    """Every 5xx answered, from the metrics: exact where the log entries read are a floor."""
    window = ""
    if counted.since > report.scope.since:
        window = f", since {_fmt(counted.since)} UTC (metrics retention)"
    console.print(f"[bold]5xx requests[/] counted by {escape(counted.source)}{window}")
    if counted.counts:
        read: dict[tuple[str, str, int], int] = {}
        for group in report.groups:
            failure = group.latest
            if failure.http_status is not None:
                key = (failure.project_id, failure.workload, failure.http_status)
                read[key] = read.get(key, 0) + group.count
        table = Table()
        for column in ("Where", "Status", "Requests", "Log entries read"):
            table.add_column(column, overflow="fold")
        for item in counted.counts:
            entries = read.get((item.project_id, item.service, item.status), 0)
            cut = " [yellow](cut)[/]" if item.project_id in report.truncated_projects else ""
            table.add_row(
                f"{escape(item.project_id)}\n[dim]{escape(item.service)}[/]",
                str(item.status),
                f"{item.count:,}",
                f"{entries:,}{cut}",
            )
        console.print(table)
    else:
        console.print("No 5xx answered by a Cloud Run service in the projects whose metrics could be read.")
    _metrics_unreachable(counted, console)


def _metrics_unreachable(counted: ServerErrors, console: Console) -> None:
    """One line per reason: a role without the metrics permission leaves out many projects at once."""
    by_reason: dict[str, list[str]] = {}
    for item in counted.unreachable:
        by_reason.setdefault(item.reason, []).append(item.project_id)
    for why, projects in by_reason.items():
        shown = ", ".join(projects[:5]) + (f" and {len(projects) - 5} more" if len(projects) > 5 else "")
        console.print(f"[yellow]5xx not counted[/] for {escape(shown)}: {escape(why)} [dim](unknown, not absent)[/]")


def coverage_table(report: CoverageReport, console: Console) -> None:
    console.print(f"[bold]Parent[/]    {escape(report.parent)}")
    for source in report.sources:
        console.print(f"[bold]Source[/]    {escape(source)}")
    console.print(f"[bold]Window[/]    {_fmt(report.scope.since)} → {_fmt(report.scope.until)} UTC (last change)")
    console.print(f"[bold]Collected[/] {_fmt(report.collected_at)} UTC")
    console.print()
    if report.audit_error:
        console.print(f"[red]Audit logs unreadable[/]: {escape(report.audit_error)} [dim](last changes unknown)[/]")
        console.print()

    if not report.projects:
        console.print(f"No active project under {escape(report.parent)}, and no change recorded in the window.")
        return

    table = Table()
    for column in ("Project", "Listed", "Last change (UTC)", "Logs"):
        table.add_column(column, overflow="fold")
    for project in report.projects:
        name = escape(project.project_id)
        if project.display_name and project.display_name != project.project_id:
            name += f"\n[dim]{escape(project.display_name)}[/]"
        table.add_row(
            name,
            "yes" if project.listed else "[yellow]no[/]",
            _last_change(project.last_change, report.audit_error),
            "readable" if project.logs_error is None else f"[red]{escape(project.logs_error)}[/]",
        )
    console.print(table)

    unlisted = sum(not project.listed for project in report.projects)
    unreadable = sum(project.logs_error is not None for project in report.projects)
    console.print(
        f"{len(report.projects)} projects: {unreadable} with unreadable logs, {unlisted} not listed under the parent."
    )
    if unlisted:
        console.print(
            "[yellow]Not listed[/]: seen in the audit logs but not under the parent, usually a folder "
            "you cannot browse (roles/browser)."
        )


def _last_change(moment: datetime | None, audit_error: str | None) -> str:
    if audit_error:
        return "[red]unknown[/]"
    return _fmt(moment) if moment else "[dim]none in window[/]"


_STATUS_STYLE = {CheckStatus.OK: "green", CheckStatus.MISSING: "red", CheckStatus.UNKNOWN: "yellow"}


def doctor_table(report: DoctorReport, console: Console, member: str) -> None:
    console.print(f"[bold]Source[/]    {escape(report.source)}")
    console.print(f"[bold]Collected[/] {_fmt(report.collected_at)} UTC")
    console.print()

    table = Table()
    for column in ("Check", "Resource", "Needed by", "Status", "Detail"):
        table.add_column(column, overflow="fold")
    for check in report.checks:
        detail = check.error or ", ".join(check.missing) or check.requirement.purpose
        if check.nothing_held:
            detail += " (none held: also check that it exists)"
        style = _STATUS_STYLE[check.status]
        table.add_row(
            check.requirement.target,
            escape(check.resource),
            ", ".join(check.requirement.needed_by),
            f"[{style}]{check.status}[/]",
            escape(detail),
        )
    console.print(table)

    commands = [command for check in report.checks for command in grant_commands(check, member)]
    if commands:
        console.print()
        console.print("[bold]To grant what is missing[/] (an administrator runs, once):")
        for command in dict.fromkeys(commands):  # same command once, in order
            console.print(escape(command), soft_wrap=True)
    elif report.ok:
        console.print("Every source Orbee is configured to read is readable.")


def changes_json(report: ChangesReport) -> str:
    return json.dumps(payloads.changes(report), indent=2)


def failures_json(report: FailuresReport) -> str:
    return json.dumps(payloads.failures(report), indent=2)


def doctor_json(report: DoctorReport, member: str) -> str:
    return json.dumps(payloads.doctor(report, member), indent=2)


def coverage_json(report: CoverageReport) -> str:
    return json.dumps(payloads.coverage(report), indent=2)


def _unreachable(projects: tuple[UnreachableProject, ...], facts: str, console: Console) -> None:
    for item in projects:
        reason = f"{escape(item.project_id)}: {escape(item.reason)}"
        console.print(f"[red]Unreachable[/] {reason} [dim]({facts} unknown, not absent)[/]")
    if projects:
        console.print()


def _header(source: str, scope: Scope, collected_at: datetime, console: Console, projects: str | None = None) -> None:
    if projects is None:
        projects = ", ".join(sorted(scope.projects)) if scope.projects else "every project the source covers"
    console.print(f"[bold]Source[/]    {escape(source)}")
    console.print(f"[bold]Scope[/]     {escape(projects)}")
    console.print(f"[bold]Window[/]    {_fmt(scope.since)} → {_fmt(scope.until)} UTC")
    console.print(f"[bold]Collected[/] {_fmt(collected_at)} UTC")
    console.print()


def _count(n: int, singular: str, plural: str | None = None) -> str:
    """`1 request`, `2 requests`: the noun agrees with the count."""
    return f"{n:,} {singular if n == 1 else plural or singular + 's'}"


def _fmt(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def access_table(report: AccessReport, console: Console) -> None:
    console.print(f"[bold]Parent[/]    {escape(report.parent)}")
    console.print(f"[bold]Source[/]    {escape(report.source)}")
    console.print(f"[bold]Collected[/] {_fmt(report.collected_at)} UTC")
    narrowed = {"member": report.match.member, "role": report.match.role, "resource": report.match.resource}
    shown = [f"{name} contains {value!r}" for name, value in narrowed.items() if value is not None]
    if report.risky_only:
        shown.append("risky only")
    if shown:
        console.print(f"[bold]Filter[/]    {escape(', '.join(shown))}")
    domains = ", ".join(sorted(report.internal_domains)) or "unknown: external members not assessed"
    console.print(f"[bold]Internal[/]  {escape(domains)}")
    console.print()

    if not report.grants:
        console.print("No binding matches under the parent.")
    else:
        table = Table()
        for column in ("Member", "Role", "Resource", "Risks"):
            table.add_column(column, overflow="fold")
        for grant in report.grants:
            binding = grant.binding
            resource = binding.resource.removeprefix("//").replace("cloudresourcemanager.googleapis.com/", "")
            if binding.condition:
                resource += f"\n[dim]if {escape(binding.condition)}[/]"
            table.add_row(
                escape(binding.member),
                escape(binding.role),
                resource if binding.condition else escape(resource),
                "[red]" + ", ".join(grant.risks) + "[/]" if grant.risks else "",
            )
        console.print(table)
    console.print(f"{len(report.grants)} bindings, {sum(1 for grant in report.grants if grant.risks)} with a risk.")
    if report.truncated:
        console.print("[yellow]Cut at --limit:[/] bindings are missing; narrow with --member, --role or --resource.")


def access_json(report: AccessReport) -> str:
    return json.dumps(payloads.access(report), indent=2)


_VERDICT_STYLE = {
    Verdict.GRANTED: "bold green",
    Verdict.CONDITIONAL: "yellow",
    Verdict.NO_PATH_FOUND: "bold",
    Verdict.UNKNOWN: "bold yellow",
}


def access_check_table(check: AccessCheck, console: Console) -> None:
    console.print(f"[bold]Scope[/]     {escape(check.scope)}")
    console.print(f"[bold]Source[/]    {escape(check.source)}")
    console.print(f"[bold]Collected[/] {_fmt(check.collected_at)} UTC")
    asked = f"{check.principal} → {short_resource(check.resource)}"
    if check.permissions:
        asked += f" ({', '.join(check.permissions)})"
    console.print(f"[bold]Question[/]  {escape(asked)}")
    console.print()
    style = _VERDICT_STYLE[check.verdict]
    console.print(f"[{style}]{escape(str(check.verdict).replace('_', ' ').capitalize())}[/]  {escape(answer(check))}")

    if check.paths:
        table = Table()
        for column in ("Role", "Granted on", "Through", "Condition"):
            table.add_column(column, overflow="fold")
        for path in check.paths:
            granted_on = escape(short_resource(path.granted_on)) + (
                " [dim](inherited)[/]" if check.is_inherited(path) else ""
            )
            through = " → ".join(path.via_groups) or (path.member if path.member != check.principal else "direct")
            condition = ""
            if path.condition:
                met = {True: "met", False: "not met", None: "depends on the request"}[path.condition_met]
                condition = f"{escape(path.condition)} [dim]({met})[/]"
            table.add_row(escape(path.role), granted_on, escape(through), condition)
        console.print(table)
    for gap in check.analysis.gaps:
        console.print(f"[yellow]Not seen[/]: {escape(gap)}")
    console.print("[dim]Not checked: " + escape("; ".join(LIMITS)) + ".[/]")


def access_check_json(check: AccessCheck) -> str:
    return json.dumps(payloads.access_check(check), indent=2)


_LEAD_STYLE = {
    LeadStrength.STRONG: "bold red",
    LeadStrength.POSSIBLE: "yellow",
    LeadStrength.UNLIKELY: "dim",
    LeadStrength.EXCLUDED: "dim",
}


def _incident_metrics(report: IncidentReport, console: Console) -> None:
    if report.metrics_source is None or report.first_failure is None:
        return
    for item in report.metrics_at_start():
        metrics = item.metrics
        step = int(metrics.step.total_seconds() // 60)
        console.print(
            f"\n[bold]Metrics[/]  {escape(metrics.service)} [dim]({escape(report.metrics_source)}, "
            f"{step} min steps, {_fmt(metrics.since)} → {_fmt(metrics.until)} UTC)[/]"
        )
        console.print(f"  before the start  {_phase_line(item.before)}")
        console.print(f"  after the start   {_phase_line(item.after)}")
        console.print(f"  {_errors_start_line(item, report.first_failure)}")
    for error in report.metrics_errors:
        console.print(f"\n[yellow]Metrics not read[/]: {escape(error)}")


def _phase_line(phase: Phase | None) -> str:
    if phase is None:
        return "[dim]no data point: no request and no instance reported[/]"
    latency = f"p95 {phase.latency_p95_ms:,.0f} ms" if phase.latency_p95_ms is not None else "p95 unknown"
    instances = f"{phase.max_instances} instances max" if phase.max_instances is not None else "instances unknown"
    return f"{phase.requests_per_minute:,} req/min · {phase.server_errors:,} 5xx · {latency} · {instances}"


def _errors_start_line(item: MetricsAtStart, first_failure: datetime) -> str:
    if item.errors_start is None:
        return "[dim]no 5xx in the metrics before the first failure logged[/]"
    if item.failing_from_first_step:
        return f"[yellow]5xx from the first step read ({_fmt(item.errors_start)} UTC): the start is earlier[/]"
    lead = (first_failure - item.errors_start).total_seconds()
    when = f"{lead / 60:.0f} min before the first failure logged" if lead >= 60 else "with the first failure logged"
    return f"5xx started {_fmt(item.errors_start)} UTC per the metrics, {when}"


def incident_table(report: IncidentReport, console: Console) -> None:
    failures = report.failures
    subject = f"{report.project} / {report.workload}" if report.workload else report.project
    console.print(f"[bold]Incident[/]  {escape(subject)}")
    sources = [failures.source] + ([report.changes.source] if report.changes else [])
    for source in sources + ([report.metrics_source] if report.metrics_source else []):
        console.print(f"[bold]Source[/]    {escape(source)}")
    console.print(f"[bold]Collected[/] {_fmt(failures.collected_at)} UTC")
    for item in failures.unreachable:
        console.print(f"[red]Unreachable[/] {escape(item.project_id)}: {escape(item.reason)}")
    console.print()

    if report.episode is None:
        console.print(f"No failure since {_fmt(failures.scope.since)} UTC: no incident to explain.")
        return

    if len(report.episodes) > 1:
        others = ", ".join(_fmt(episode.start) for episode in report.episodes if episode is not report.episode)
        console.print(f"[bold]Episodes[/]  {len(report.episodes)}; the others started {others} UTC (--at to pick one)")
    console.print(
        f"[bold]Failures[/]  start {_fmt(report.first_failure)}, last {_fmt(report.last_failure)} UTC, "
        f"{_count(len(report.episode.groups), 'group')}"
    )
    table = Table()
    for column in ("First seen", "Workload", "What", "Entries", "Error"):
        table.add_column(column, overflow="fold")
    for group in report.episode.groups[:10]:
        failure = group.latest
        table.add_row(
            _fmt(group.first_seen),
            escape(failure.workload),
            escape(f"{failure.kind}: {failure.subject}"),
            str(group.count),
            escape(failure.headline[:120]),
        )
    console.print(table)

    lookback = int(report.lookback.total_seconds() // 60)
    console.print(f"\n[bold]Leads[/]  changes from {lookback} min before the start; hypotheses, not causes")
    ranked = [lead for lead in report.leads if lead.strength in (LeadStrength.STRONG, LeadStrength.POSSIBLE)]
    shown = ranked[:10] + [lead for lead in report.leads if lead.strength is LeadStrength.EXCLUDED][:3]
    if not shown:
        console.print("No change of the project around the start of the episode.")
    else:
        leads = Table()
        for column in ("Lead", "When (UTC)", "Who", "Change", "Why"):
            leads.add_column(column, overflow="fold")
        for lead in shown:
            change = lead.change
            style = _LEAD_STYLE[lead.strength]
            leads.add_row(
                f"[{style}]{lead.strength}[/]",
                _fmt(change.timestamp),
                escape(change.actor or "unknown"),
                escape(f"{change.method}\n{change.resource_name}")
                + (f"\n[dim]{lead.changes} changes to it[/]" if lead.changes > 1 else ""),
                escape(lead.reason),
            )
        console.print(leads)
    unlikely = sum(1 for lead in report.leads if lead.strength is LeadStrength.UNLIKELY)
    if unlikely:
        console.print(
            f"[dim]{unlikely} other changes of the project, unrelated by their method: -o json lists them.[/]"
        )

    _incident_metrics(report, console)

    if report.access:
        console.print("\n[bold]Access[/]")
        for grant in report.access:
            risk = f" [red]{', '.join(grant.risks)}[/]" if grant.risks else ""
            console.print(f"  {escape(grant.binding.member)} {escape(grant.binding.role)}{risk}")
    elif report.access_error:
        console.print(f"\n[yellow]Access not read[/]: {escape(report.access_error)}")
    if report.start_uncertain and report.earliest_in_window:
        console.print(
            f"\n[yellow]Start uncertain:[/] the episode started between {_fmt(report.earliest_in_window)} UTC "
            f"(first failure of the window) and {_fmt(report.first_failure)} UTC; narrow --since or --workload."
        )
        if report.failing_at_window_start:
            console.print("[yellow]Failing since the start of the window:[/] the outage may predate it; widen --since.")
    elif report.start_uncertain:
        console.print(
            "\n[yellow]Start uncertain:[/] the failures were cut and read further back without reaching a quiet "
            "period: the episode may have started earlier; narrow --since or --workload."
        )
    if not report.complete:
        console.print(
            "\n[yellow]Incomplete:[/] failures or changes were cut at the limit; earlier ones may be missing."
        )
    if report.changes_read_in:
        console.print(f"[dim]Changes read in: {escape(', '.join(report.changes_read_in))}[/]")
    if report.shared_vpc_host is not None:
        console.print(f"[dim]Shared VPC host: {escape(report.shared_vpc_host)}, found by {report.shared_vpc_source}[/]")
    for gap in payloads._not_checked(report):
        console.print(f"[dim]Not checked: {escape(gap)}[/]")


def incident_json(report: IncidentReport) -> str:
    return json.dumps(payloads.incident(report), indent=2)


def incident_html(report: IncidentReport, version: str) -> str:
    """A self-contained page: every metric step read, more failure groups than the agent gets."""
    from orbee import incident_html as page
    from orbee.core.requests import MAX_POINTS

    return page.render(payloads.incident(report, max_groups=50, max_points=MAX_POINTS), version)


def brief_table(report: Brief, console: Console, max_failures: int = 5, max_sensitive: int = 10) -> None:
    failures, changes = report.failures, report.changes
    console.print(f"[bold]Sources[/]   {escape(failures.source)}")
    console.print(f"            {escape(changes.source)}")
    if failures.server_errors is not None:
        console.print(f"            {escape(failures.server_errors.source)}")
    under = failures.discovered_under or changes.discovered_under
    count = len(failures.scope.projects | changes.scope.projects)
    scope = f"team {report.team}, {count} projects" if report.team else f"{count} projects"
    console.print(f"[bold]Scope[/]     {escape(scope)}" + (f" under {escape(under)}" if under else ""))
    console.print(f"[bold]Window[/]    {_fmt(failures.scope.since)} → {_fmt(failures.scope.until)} UTC")
    console.print(f"[bold]Collected[/] {_fmt(failures.collected_at)} UTC")
    console.print()
    _unreachable(failures.unreachable, "failures", console)

    quiet = [section.name for section in report.teams if section.quiet]
    for section in report.teams:
        if section.quiet:
            continue
        requests = f" · {_count(section.requests_failed, '5xx request')}" if failures.server_errors is not None else ""
        console.print(
            f"[bold]{escape(section.name)}[/]  {_count(section.failed_entries, 'failed entry', 'failed entries')} in "
            f"{_count(len(section.failures), 'group')}{requests} · {_count(len(section.changes), 'change')} · "
            f"[{'red' if section.sensitive else 'dim'}]{len(section.sensitive)} sensitive[/]"
        )
        for item in section.server_errors[:max_failures]:
            console.print(
                f"  [red]✗[/] {escape(item.project_id)}/{escape(item.service)} {_count(item.count, 'request')} "
                f"answered {item.status} [dim](Cloud Monitoring)[/]"
            )
        for group in sorted(section.failures, key=lambda item: item.count, reverse=True)[:max_failures]:
            failure = group.latest
            console.print(
                f"  [red]✗[/] {escape(failure.project_id)}/{escape(failure.workload)} "
                f"{_count(group.count, 'entry', 'entries')}: "
                f"{escape(failure.headline[:100])} [dim](last {_fmt(group.last_seen)})[/]"
            )
        if len(section.failures) > max_failures:
            console.print(f"  [dim]… {len(section.failures) - max_failures} more failure groups (-o json)[/]")
        groups = section.sensitive_groups
        for group in groups[:max_sensitive]:
            times = f" ({group.count} times)" if group.count > 1 else ""
            who = escape(group.actor or "unknown")
            console.print(
                f"  [yellow]![/] {_fmt(group.latest.timestamp)} {f'[bold]{who}[/]' if group.by_person else who} "
                f"{escape(group.method)} {escape(group.resource_name)}{times}"
            )
        if len(groups) > max_sensitive:
            console.print(f"  [dim]… {len(groups) - max_sensitive} more sensitive changes (-o json)[/]")
        if section.changes:
            per_project = ", ".join(f"{escape(where)} {n}" for where, n in section.changes_per_project()[:5])
            console.print(f"  [dim]changes: {per_project}[/]")
        console.print()
    if quiet:
        console.print(f"[dim]Quiet: {escape(', '.join(quiet))}[/]")
    if failures.server_errors is not None:
        _metrics_unreachable(failures.server_errors, console)
    if not report.complete:
        console.print(
            "[yellow]Incomplete:[/] projects unreadable, or failures or changes cut at the limit; -o json says which."
        )


def brief_json(report: Brief) -> str:
    return json.dumps(payloads.brief(report), indent=2)


def bigquery_costs_table(report: BigQueryCostReport, console: Console) -> None:
    console.print(f"[bold]Scope[/]     {escape(report.scope)}")
    console.print(f"[bold]Source[/]    {escape(report.source)}")
    console.print(f"[bold]Window[/]    {_fmt(report.since)} → {_fmt(report.until)} UTC")
    console.print(f"[bold]Collected[/] {_fmt(report.collected_at)} UTC")
    console.print(f"[bold]Regions[/]   {escape(', '.join(report.regions))} [dim]({escape(report.regions_from)})[/]")
    total = report.total
    console.print(
        f"[bold]Total[/]     {total.jobs} query jobs, {format_bytes(total.bytes_billed)} billed "
        f"(~${total.estimated_usd:,.2f}), {total.slot_hours:,.1f} slot-hours"
    )
    for title, usages in (("Project", report.projects), ("Principal", report.principals)):
        if usages:
            console.print()
            _usage_table(title, usages, console)
    if report.jobs:
        console.print()
        table = Table(title="Costliest jobs")
        for column in ("Created", "Project", "Principal", "Billed", "~USD", "Slot-h", "Job"):
            table.add_column(column, overflow="fold")
        for job in report.jobs:
            table.add_row(
                _fmt(job.created),
                escape(job.project),
                escape(job.principal or "unknown"),
                format_bytes(job.bytes_billed),
                f"{job.estimated_usd:,.2f}",
                f"{job.slot_hours:,.2f}",
                f"[link={job.console_url}]open[/link]",
            )
        console.print(table)
    for error in report.region_errors:
        console.print(f"[yellow]Not read[/]: {escape(error)}")
    if report.regions_error:
        console.print(f"[yellow]Regions not listed[/]: {escape(report.regions_error)}")
    if report.groups_cut:
        console.print("[yellow]Cut[/]: more projects or principals than one query returns; the smallest are missing.")
    console.print(f"[dim]{escape(PRICE_NOTE)}.[/]")
    console.print("[dim]Not checked: " + escape("; ".join(report.not_checked)) + ".[/]")


def _usage_table(title: str, usages: tuple[Usage, ...], console: Console) -> None:
    table = Table()
    for column in (title, "Jobs", "Billed", "~USD", "Slot-h"):
        table.add_column(column, overflow="fold")
    for usage in usages:
        table.add_row(
            escape(usage.name),
            str(usage.jobs),
            format_bytes(usage.bytes_billed),
            f"{usage.estimated_usd:,.2f}",
            f"{usage.slot_hours:,.1f}",
        )
    console.print(table)


def bigquery_costs_json(report: BigQueryCostReport) -> str:
    return json.dumps(payloads.bigquery_costs(report), indent=2)


def _amounts(monies: tuple[Money, ...] | list[Money]) -> str:
    return ", ".join(f"{money.amount:,.2f} {money.currency}" for money in monies) or "-"


def waste_table(report: WasteReport, console: Console, top: int = 20) -> None:
    console.print(f"[bold]Scope[/]     {escape(report.scope)}")
    console.print(f"[bold]Source[/]    {escape(report.source)}")
    console.print(f"[bold]Collected[/] {_fmt(report.collected_at)} UTC")
    console.print(
        f"[bold]Read[/]      {report.resources_found} resources found, {report.calls} calls, "
        f"{report.evaluated} evaluated"
    )
    saving = f"saving {_amounts(report.total)} a month by Google's estimate" if report.total else "no saving estimated"
    console.print(f"[bold]Found[/]     {_count(len(report.recommendations), 'open recommendation')}, {saving}")
    if report.recommendations:
        console.print()
        kinds = Table()
        for column in ("Kind", "Recommendations", "Saving / month"):
            kinds.add_column(column, overflow="fold")
        for saving in report.by_kind():
            kinds.add_row(escape(saving.name), str(saving.recommendations), _amounts(saving.monthly_savings))
        console.print(kinds)
        console.print()
        table = Table(title=f"Top {min(top, len(report.recommendations))} of {len(report.recommendations)}")
        for column in ("Kind", "Project", "Resource", "Priority", "Saving / month", "What Google proposes"):
            table.add_column(column, overflow="fold")
        for item in report.recommendations[:top]:
            project_id = report.project_id(item.project)
            table.add_row(
                escape(item.recommender.kind.value),
                f"[link={console_url(project_id)}]{escape(project_id)}[/link]",
                escape(payloads.short_target(item.target, project_id)),
                escape(item.priority or "-"),
                _amounts([item.monthly_saving]) if item.monthly_saving else "-",
                escape(item.description[:_HEADLINE_WIDTH]),
            )
        console.print(table)
    if report.not_read:
        console.print(f"[yellow]Not read[/]: {_count(len(report.not_read), 'call')}; -o json lists them. First:")
        for item in report.not_read[:3]:
            console.print(f"  {escape(item.target)}: {escape(item.reason)}")
    if report.over_budget:
        console.print(f"[yellow]Over budget[/]: {_count(report.over_budget, 'call')} left out; raise --max-calls.")
    console.print(f"[dim]{escape(SAVING_NOTE)}.[/]")
    console.print("[dim]Not checked: " + escape("; ".join(report.not_checked)) + ".[/]")


def waste_json(report: WasteReport) -> str:
    return json.dumps(payloads.waste(report), indent=2)
