from __future__ import annotations

from datetime import UTC, datetime, timedelta
from enum import StrEnum
from importlib.metadata import version
from typing import Annotated, NoReturn

import typer
from rich.console import Console

from orbee import render
from orbee.core import window
from orbee.core.access import AccessFilter
from orbee.core.changes import AuditSource, ChangeFilter
from orbee.core.effective_access import Verdict
from orbee.core.errors import InvalidWindowError, OrbeeError
from orbee.core.failures import FailureFilter, FailureKind
from orbee.settings import load_settings
from orbee.wiring import Services, gcp_services

AT_FORMATS = [
    "%Y-%m-%d",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S%z",
    "%Y-%m-%dT%H:%M:%S.%f%z",
]
"""The times Orbee prints (2026-12-20T10:29:37+00:00, …Z) are accepted back as they are."""

app = typer.Typer(
    name="orbee",
    help="Understand your Google Cloud platform, across projects. Read-only.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)

PARTIAL_EXIT_CODE = 3
"""Exit code of an answer that is missing projects: a script must not read it as all clear."""


class Output(StrEnum):
    TABLE = "table"
    JSON = "json"


class IncidentOutput(StrEnum):
    TABLE = "table"
    JSON = "json"
    HTML = "html"


def services(audit_source: AuditSource | None = None) -> Services:  # monkeypatched in tests
    return gcp_services(load_settings(), audit_source)


Source = Annotated[
    AuditSource | None,
    typer.Option(
        "--source",
        help="Where to read the audit logs: logging (Cloud Logging, 400 days, no setup) or bigquery "
        "(the org-setup sink). Default: ORBEE_AUDIT_SOURCE, else logging.",
    ),
]


def parse_window(value: str) -> timedelta:
    """`30m`, `24h`, `7d` → timedelta, as a usage error for anything else."""
    try:
        return window.parse_window(value)
    except InvalidWindowError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _version_callback(show: bool) -> None:
    if show:
        typer.echo(f"orbee {version('orbee')}")
        raise typer.Exit


@app.callback()
def main(
    _version: Annotated[
        bool, typer.Option("--version", callback=_version_callback, is_eager=True, help="Show the version and exit.")
    ] = False,
) -> None:
    pass


@app.command()
def changes(
    since: Annotated[str, typer.Option(help="Look-back window: 30m, 24h, 7d.")] = "24h",
    project: Annotated[
        list[str] | None, typer.Option("--project", "-p", help="Only this project ID (repeatable).")
    ] = None,
    limit: Annotated[int, typer.Option(min=1, max=5000, help="Maximum number of changes shown.")] = 200,
    method: Annotated[
        str | None, typer.Option(help="Only methods containing this text, e.g. UpdateProject, SetIamPolicy.")
    ] = None,
    resource: Annotated[
        str | None, typer.Option(help="Only resource names containing this text, e.g. a service or bucket name.")
    ] = None,
    actor: Annotated[str | None, typer.Option(help="Only principals containing this text, e.g. alice@.")] = None,
    source: Source = None,
    output: Annotated[Output, typer.Option("--output", "-o")] = Output.TABLE,
) -> None:
    """What changed on the platform: deployments, IAM, configuration (Admin Activity audit logs).

    Without --project, reads every project under ORBEE_PARENT and the parent itself. Exits with 3
    when a project could not be read: its changes are unknown, not absent.
    """
    window = parse_window(since)
    try:
        match = ChangeFilter(method=method, resource=resource, actor=actor)
        report = services(audit_source=source).list_changes(datetime.now(UTC) - window, project or (), limit, match)
    except OrbeeError as exc:
        _fail(exc)

    if output is Output.JSON:
        typer.echo(render.changes_json(report))
    else:
        render.changes_table(report, Console())
    if report.unreachable:
        raise typer.Exit(code=PARTIAL_EXIT_CODE)


@app.command()
def failures(
    project: Annotated[
        list[str] | None,
        typer.Option("--project", "-p", help="Project ID (repeatable). Default: every project under ORBEE_PARENT."),
    ] = None,
    since: Annotated[str, typer.Option(help="Look-back window: 30m, 24h, 7d.")] = "24h",
    limit: Annotated[int, typer.Option(min=1, max=10000, help="Maximum error entries read per project.")] = 500,
    service: Annotated[
        str | None, typer.Option(help="Only this product: cloud_run, bigquery, composer or vpc_sc.")
    ] = None,
    kind: Annotated[
        FailureKind | None, typer.Option(help="Only this kind, e.g. request (5xx), container, job, denied.")
    ] = None,
    workload: Annotated[
        str | None, typer.Option(help="Only workloads (service, job, environment, principal) containing this text.")
    ] = None,
    output: Annotated[Output, typer.Option("--output", "-o")] = Output.TABLE,
) -> None:
    """What failed: Cloud Run 5xx, container and application errors, job executions, Airflow (Composer)
    errors, BigQuery jobs, requests refused by a VPC Service Controls perimeter.

    Exits with 3 when a project could not be read: its failures are unknown, not absent.
    """
    window = parse_window(since)
    try:
        match = FailureFilter(service=service, kind=kind, workload=workload)
        report = services().list_failures(datetime.now(UTC) - window, project or (), limit, match)
    except OrbeeError as exc:
        _fail(exc)

    if output is Output.JSON:
        typer.echo(render.failures_json(report))
    else:
        render.failures_table(report, Console())
    if report.unreachable:
        raise typer.Exit(code=PARTIAL_EXIT_CODE)


def _fail(exc: OrbeeError) -> NoReturn:
    Console(stderr=True).print(f"[red]error:[/] {exc}")
    raise typer.Exit(code=1) from exc


@app.command()
def coverage(
    since: Annotated[str, typer.Option(help="Window for the last change of each project: 30m, 24h, 7d.")] = "7d",
    source: Source = None,
    output: Annotated[Output, typer.Option("--output", "-o")] = Output.TABLE,
) -> None:
    """Which projects under ORBEE_PARENT Orbee sees, and where it is blind (unlisted project, unreadable logs).

    Exits with 3 when there is a blind spot.
    """
    window = parse_window(since)
    try:
        report = services(audit_source=source).coverage(datetime.now(UTC) - window)
    except OrbeeError as exc:
        _fail(exc)

    if output is Output.JSON:
        typer.echo(render.coverage_json(report))
    else:
        render.coverage_table(report, Console())
    if not report.complete:
        raise typer.Exit(code=PARTIAL_EXIT_CODE)


@app.command()
def doctor(
    project: Annotated[
        list[str] | None,
        typer.Option("--project", "-p", help="Check this project (repeatable) instead of ORBEE_PARENT."),
    ] = None,
    member: Annotated[
        str, typer.Option(help="Principal to grant in the printed commands, e.g. group:platform@example.com.")
    ] = "MEMBER",
    source: Source = None,
    output: Annotated[Output, typer.Option("--output", "-o")] = Output.TABLE,
) -> None:
    """Which permissions you miss to read each source, and the commands that grant them.

    Only checks (testIamPermissions): Orbee never grants anything. Exits with 3 when a
    permission is missing or could not be checked.
    """
    try:
        report = services(audit_source=source).doctor(project or ())
    except OrbeeError as exc:
        _fail(exc)

    if output is Output.JSON:
        typer.echo(render.doctor_json(report, member))
    else:
        render.doctor_table(report, Console(), member)
    if not report.ok:
        raise typer.Exit(code=PARTIAL_EXIT_CODE)


@app.command()
def access(
    member: Annotated[
        str | None, typer.Option(help="Only members containing this text: alice@, group:platform, allUsers.")
    ] = None,
    role: Annotated[str | None, typer.Option(help="Only roles containing this text: roles/owner, storage.")] = None,
    resource: Annotated[
        str | None, typer.Option(help="Only resources containing this text: a project, bucket or dataset.")
    ] = None,
    risky: Annotated[
        bool, typer.Option("--risky", help="Only bindings with a risk: public, basic role to a person, external.")
    ] = False,
    limit: Annotated[int, typer.Option(min=1, max=50000, help="Maximum number of bindings read.")] = 5000,
    output: Annotated[Output, typer.Option("--output", "-o")] = Output.TABLE,
) -> None:
    """Who has access: every IAM binding under ORBEE_PARENT (organization, folders, projects, resources).

    Exits with 3 when the bindings are cut at --limit: missing is not proof of no access.
    """
    try:
        match = AccessFilter(member=member, role=role, resource=resource)
        report = services().list_access(match, limit, risky)
    except OrbeeError as exc:
        _fail(exc)

    if output is Output.JSON:
        typer.echo(render.access_json(report))
    else:
        render.access_table(report, Console())
    if not report.complete:
        raise typer.Exit(code=PARTIAL_EXIT_CODE)


NO_PATH_EXIT_CODE = 4


@app.command()
def can(
    principal: Annotated[
        str, typer.Argument(help="Who: user:alice@example.com, group:…, serviceAccount:…, or a bare email.")
    ],
    resource: Annotated[
        str,
        typer.Argument(
            help="What: projects/<id>, folders/<n>, organizations/<n> or a full resource name, "
            "e.g. //storage.googleapis.com/projects/_/buckets/<bucket>."
        ),
    ],
    permission: Annotated[
        list[str] | None,
        typer.Option("--permission", "-P", help="Only this permission (repeatable), e.g. storage.objects.get."),
    ] = None,
    output: Annotated[Output, typer.Option("--output", "-o")] = Output.TABLE,
) -> None:
    """Can PRINCIPAL reach RESOURCE: the bindings that give access, through groups and parents (Policy Analyzer).

    One question is one Policy Analyzer query: 20 per organization per day without Security
    Command Center Premium or Enterprise. Exits with 0 when access is granted, 3 when it is
    unknown or depends on an IAM condition, 4 when no path is found.
    """
    try:
        check = services().check_access(principal, resource, permission or ())
    except OrbeeError as exc:
        _fail(exc)

    if output is Output.JSON:
        typer.echo(render.access_check_json(check))
    else:
        render.access_check_table(check, Console())
    if check.verdict is Verdict.NO_PATH_FOUND:
        raise typer.Exit(code=NO_PATH_EXIT_CODE)
    if check.verdict is not Verdict.GRANTED:
        raise typer.Exit(code=PARTIAL_EXIT_CODE)


@app.command()
def incident(
    project: Annotated[str, typer.Option("--project", "-p", help="The project where it fails.")],
    workload: Annotated[
        str | None, typer.Option(help="Only this workload: a Cloud Run service or job, a Composer environment.")
    ] = None,
    since: Annotated[str, typer.Option(help="How far back to look for failures: 30m, 24h, 7d.")] = "24h",
    lookback: Annotated[str, typer.Option(help="How far before the start of the episode to look for changes.")] = "1h",
    at: Annotated[
        datetime | None,
        typer.Option(
            help="Investigate the episode at this time (UTC unless an offset is given), not the latest one.",
            formats=AT_FORMATS,
        ),
    ] = None,
    related: Annotated[
        list[str] | None,
        typer.Option(
            help="Also read the changes of this project (repeatable): shared secrets or databases. "
            "The Shared VPC host is found and read on its own."
        ),
    ] = None,
    output: Annotated[
        IncidentOutput,
        typer.Option("--output", "-o", help="html: a self-contained page with the timeline (-o html > incident.html)."),
    ] = IncidentOutput.TABLE,
) -> None:
    """What failed, what changed just before, and which changes are leads, on one timeline.

    Leads are ranked by a stated rule (same workload, delay, cross-cutting change) and are
    hypotheses. Exits with 3 when failures or changes were cut or a source could not be read.
    """
    window, before = parse_window(since), parse_window(lookback)
    try:
        moment = None if at is None else at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)
        report = services().investigate_incident(
            project, datetime.now(UTC) - window, workload, before, moment, related or ()
        )
    except OrbeeError as exc:
        _fail(exc)

    if output is IncidentOutput.JSON:
        typer.echo(render.incident_json(report))
    elif output is IncidentOutput.HTML:
        typer.echo(render.incident_html(report, version("orbee")))
    else:
        render.incident_table(report, Console())
    if not report.complete:
        raise typer.Exit(code=PARTIAL_EXIT_CODE)


@app.command()
def brief(
    since: Annotated[str, typer.Option(help="Look-back window: 30m, 24h, 7d.")] = "24h",
    team: Annotated[str | None, typer.Option(help="Only this team of the ownership file.")] = None,
    owners: Annotated[
        str | None,
        typer.Option(help="TOML file of teams, their projects and workloads. Default: ORBEE_OWNERS."),
    ] = None,
    output: Annotated[Output, typer.Option("--output", "-o")] = Output.TABLE,
) -> None:
    """The morning brief: what failed, what changed and which changes are sensitive, per team.

    Without an ownership file, one section for the organization. Exits with 3 when the answer is partial.
    """
    window = parse_window(since)
    try:
        report = services().brief(datetime.now(UTC) - window, team, owners)
    except OrbeeError as exc:
        _fail(exc)

    if output is Output.JSON:
        typer.echo(render.brief_json(report))
    else:
        render.brief_table(report, Console())
    if not report.complete:
        raise typer.Exit(code=PARTIAL_EXIT_CODE)


@app.command("bigquery-costs")
def bigquery_costs(
    since: Annotated[str, typer.Option(help="Look-back window, up to 180 days: 24h, 7d, 30d.")] = "30d",
    top: Annotated[int, typer.Option(min=1, max=100, help="Projects, principals and jobs listed.")] = 10,
    region: Annotated[
        list[str] | None,
        typer.Option(
            help="Read this region (repeatable): eu, us, europe-west1. Default: the dataset locations, plus eu and us."
        ),
    ] = None,
    output: Annotated[Output, typer.Option("--output", "-o")] = Output.TABLE,
) -> None:
    """Which projects, principals and query jobs bill the most in BigQuery, across the organization.

    From INFORMATION_SCHEMA.JOBS_BY_ORGANIZATION: bytes billed, an on-demand estimate in USD and
    slot-hours. Exits with 3 when a region could not be read.
    """
    window = parse_window(since)
    try:
        report = services().bigquery_costs(datetime.now(UTC) - window, top, region or ())
    except OrbeeError as exc:
        _fail(exc)

    if output is Output.JSON:
        typer.echo(render.bigquery_costs_json(report))
    else:
        render.bigquery_costs_table(report, Console())
    if not report.complete:
        raise typer.Exit(code=PARTIAL_EXIT_CODE)


@app.command()
def waste(
    max_calls: Annotated[
        int, typer.Option(min=1, max=5000, help="Recommender calls at most; the free read quota is 100 a minute.")
    ] = 90,
    unattended: Annotated[
        bool, typer.Option(help="Read the unattended projects too (one call on the organization).")
    ] = True,
    top: Annotated[int, typer.Option(min=1, max=500, help="Recommendations listed in the table.")] = 20,
    output: Annotated[Output, typer.Option("--output", "-o")] = Output.TABLE,
) -> None:
    """What runs for nothing across the organization: idle, oversized and unattended, with Google's saving.

    Google's open recommendations (Recommender API), asked only where Cloud Asset Inventory finds
    a resource: to check, never applied. Exits with 3 when calls failed or were left out.
    """
    try:
        report = services().waste(max_calls, unattended)
    except OrbeeError as exc:
        _fail(exc)

    if output is Output.JSON:
        typer.echo(render.waste_json(report))
    else:
        render.waste_table(report, Console(), top)
    if not report.complete:
        raise typer.Exit(code=PARTIAL_EXIT_CODE)


@app.command()
def mcp() -> None:
    """Serve the same questions as MCP tools over stdio, for Claude Code, Gemini CLI and other MCP clients."""
    from orbee.mcp import serve  # the MCP SDK is loaded only for this command

    serve()
