"""MCP entrypoint: the operations of orbee.service as read-only tools, for any MCP client.

Same `Services` as the CLI, other transport: no operation is implemented twice. Tools return
the payloads of orbee.payloads, so an agent gets the answer contract (source, scope, window,
collection time, completeness) with every fact.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from functools import cache
from importlib.metadata import version
from typing import Annotated, Any, Literal

from mcp.server.apps import Apps, client_supports_apps
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field

from orbee import incident_app, payloads, render
from orbee.core.access import AccessFilter
from orbee.core.changes import AuditSource, ChangeFilter
from orbee.core.errors import OrbeeError
from orbee.core.failures import FailureFilter, FailureKind
from orbee.core.window import parse_window
from orbee.settings import load_settings
from orbee.wiring import Services, gcp_services, utc_now

INSTRUCTIONS = """\
Orbee answers questions about a Google Cloud organization across its projects: what to look at this
morning (morning_brief: failures, changes and sensitive changes per team), what happened to
a service (investigate_incident: failures, changes before them and ranked leads), what changed
(Admin Activity audit logs), what failed (Cloud Run services and jobs, Cloud Composer / Airflow, BigQuery jobs,
requests refused by a VPC Service Controls perimeter)
who has access (IAM bindings of every resource), whether someone can reach a resource and through which group
or parent (check_access, rate-limited: once per question), what BigQuery costs per project, principal and job
(bigquery_costs), what runs for nothing: idle, oversized and unattended (find_waste), which projects it can see
(coverage) and which permissions it misses (doctor). It is read-only.

When you report an answer:
- State its source, its projects, its window (since → until, UTC) and its collected_at.
- Treat `unreachable` projects and coverage blind spots as unknown, never as healthy, and say so. `complete: false` or
  `truncated: true` means facts may be missing: say which, and narrow the window or the projects.
- A change close in time to a failure is a lead to check, never a proven cause: call it a
  hypothesis and give the evidence_url of both.
- Link facts to their evidence_url so a person can check them in the Google Cloud console.
"""

_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)

Window = Annotated[str, Field(description="Look-back window ending now: 30m, 24h or 7d.")]
Source = Annotated[
    AuditSource | None,
    Field(
        description="Where to read the audit logs: logging (Cloud Logging, 400 days, no setup) or bigquery "
        "(the org-setup sink, history from its setup on). Empty means the configured default."
    ),
]


def build_server(services: Callable[..., Services], clock: Callable[[], datetime]) -> MCPServer:
    """The Orbee MCP server over `services`: GCP adapters in production, fakes in tests."""
    server = MCPServer(
        name="orbee",
        title="Orbee",
        version=version("orbee"),
        instructions=INSTRUCTIONS,
        extensions=[_incident_app(services, clock)],
    )

    @server.tool(annotations=_READ_ONLY, structured_output=True)
    def list_changes(
        since: Window = "24h",
        projects: Annotated[
            list[str] | None,
            Field(description="Project IDs; empty means the configured organization or folder and its projects."),
        ] = None,
        limit: Annotated[int, Field(ge=1, le=500, description="Maximum number of changes returned.")] = 100,
        until: Annotated[
            datetime | None,
            Field(
                description="End of the window, ISO 8601 (2026-11-27T22:30:00Z); default now. The window is "
                "[until - since, until): until a failure's first_seen and since 1h gives what changed just before it."
            ),
        ] = None,
        method: Annotated[
            str | None,
            Field(description="Only methods containing this text (any case): UpdateProject, SetIamPolicy..."),
        ] = None,
        resource: Annotated[
            str | None, Field(description="Only resource names containing this text: a project, service, bucket...")
        ] = None,
        actor: Annotated[
            str | None, Field(description="Only principals containing this text: alice@, a group...")
        ] = None,
        source: Source = None,
    ) -> dict[str, Any]:
        """What changed on the platform: deployments, IAM and configuration changes, with who made them.

        Reads the Admin Activity audit logs across the organization or folder. Most recent first;
        `truncated` tells a cut answer, and a project listed in `unreachable` could not be read:
        its changes are unknown, not absent. To answer "who changed X", narrow with method, resource
        or actor and widen the window (up to 400d): the filter applies before the limit. A long
        window across the organization takes up to half a minute; naming the projects is faster.

        To find what changed before a failure, ask per failure, not per week: until its first_seen,
        since 1h, its project, and resource set to the workload name. `summary` counts the changes
        returned per place and method.
        """
        if until is not None and until.tzinfo is None:
            until = until.replace(tzinfo=UTC)  # a time without offset is read as UTC, like every answer
        end = until or clock()
        report = _answer(
            lambda: services(audit_source=source).list_changes(
                end - parse_window(since),
                projects or (),
                limit,
                ChangeFilter(method=method, resource=resource, actor=actor),
                until=until,
            )
        )
        return payloads.changes(report, compact=True)

    @server.tool(annotations=_READ_ONLY, structured_output=True)
    def list_failures(
        projects: Annotated[
            list[str] | None,
            Field(description="Project IDs; empty means every active project under the configured organization."),
        ] = None,
        since: Window = "24h",
        service: Annotated[
            Literal["cloud_run", "bigquery", "composer", "vpc_sc"] | None,
            Field(description="Only this product; vpc_sc: requests a service perimeter refused."),
        ] = None,
        kind: Annotated[
            FailureKind | None,
            Field(
                description="Only this kind: request (5xx), container, application, job_execution, job, denied, task..."
            ),
        ] = None,
        workload: Annotated[
            str | None,
            Field(description="Only workloads containing this text: a service, job, environment, principal."),
        ] = None,
        max_groups: Annotated[int, Field(ge=1, le=1000, description="Most recent failure groups returned.")] = 50,
        detail: Annotated[
            bool, Field(description="Full messages (tracebacks) instead of the first line of each failure.")
        ] = False,
        limit: Annotated[int, Field(ge=1, le=10000, description="Maximum error entries read per project.")] = 500,
    ) -> dict[str, Any]:
        """What failed: Cloud Run 5xx requests, container failures (crash, memory, startup), application
        errors and job executions; Cloud Composer (Airflow) task, DAG import and scheduler errors;
        BigQuery jobs that failed or were refused, with the principal that ran them.

        Read at the source in Cloud Logging, project by project, and grouped per task run, job
        execution, HTTP status or recurring error. A project whose logs cannot be read is listed
        in `unreachable`: its failures are unknown, not absent.

        `summary` counts every group per project, product and kind: read it first, then narrow with
        projects, service, kind or workload rather than raising max_groups. `groups_total` against
        `groups_shown` tells how many groups were left out.
        """
        report = _answer(
            lambda: services().list_failures(
                _since(since, clock),
                projects or (),
                limit,
                FailureFilter(service=service, kind=kind, workload=workload),
            )
        )
        return payloads.failures(report, detail=detail, max_groups=max_groups)

    @server.tool(annotations=_READ_ONLY, structured_output=True)
    def coverage(since: Window = "7d", source: Source = None) -> dict[str, Any]:
        """Which projects of the configured organization or folder Orbee sees, and where it is blind.

        For every project: listed under the parent or only seen in the audit logs, time of its
        last change in the window, logs readable or not with the reason. Call it before
        concluding that nothing failed or changed across the organization.
        """
        report = _answer(lambda: services(audit_source=source).coverage(_since(since, clock)))
        return payloads.coverage(report)

    @server.tool(annotations=_READ_ONLY, structured_output=True)
    def doctor(
        projects: Annotated[
            list[str] | None,
            Field(description="Check these projects instead of the configured organization or folder."),
        ] = None,
        source: Source = None,
    ) -> dict[str, Any]:
        """Which permissions the caller misses to read each source, and the commands an administrator
        runs to grant them. Call it when a tool reports a source as unreachable or unknown.
        """
        report = _answer(lambda: services(audit_source=source).doctor(projects or ()))
        return payloads.doctor(report)

    @server.tool(annotations=_READ_ONLY, structured_output=True)
    def list_access(
        member: Annotated[
            str | None, Field(description="Only members containing this text: alice@, group:platform, allUsers.")
        ] = None,
        role: Annotated[str | None, Field(description="Only roles containing this text: roles/owner, storage.")] = None,
        resource: Annotated[
            str | None, Field(description="Only resources containing this text: a project, bucket or dataset.")
        ] = None,
        risky_only: Annotated[
            bool, Field(description="Only bindings with a risk: public, basic role to a person, external member.")
        ] = False,
        limit: Annotated[int, Field(ge=1, le=50000, description="Maximum number of bindings returned.")] = 5000,
    ) -> dict[str, Any]:
        """Who has access: every IAM binding of the configured organization or folder, its folders,
        projects and resources (buckets, datasets, secrets...), with its risks.

        Direct bindings only: access through a group's members or inherited from a parent is not
        expanded: an empty answer is not proof of no access. For "can X access Y", call check_access,
        which expands them. `truncated` means bindings are
        missing. To find who granted a binding and when, call list_changes with method SetIamPolicy.
        """
        report = _answer(
            lambda: services().list_access(AccessFilter(member=member, role=role, resource=resource), limit, risky_only)
        )
        return payloads.access(report)

    @server.tool(annotations=_READ_ONLY, structured_output=True)
    def check_access(
        principal: Annotated[
            str, Field(description="Who: user:alice@example.com, group:…, serviceAccount:…, or a bare email.")
        ],
        resource: Annotated[
            str,
            Field(
                description="What: projects/<id>, folders/<n>, organizations/<n> or a full resource name, e.g. "
                "//storage.googleapis.com/projects/_/buckets/<bucket>, "
                "//bigquery.googleapis.com/projects/<p>/datasets/<d>."
            ),
        ],
        permissions: Annotated[
            list[str] | None,
            Field(description="Only these permissions, e.g. storage.objects.get; empty means any role."),
        ] = None,
    ) -> dict[str, Any]:
        """Can a principal reach a resource: the IAM bindings that give access, directly, through nested
        groups or inherited from a folder or the organization, from Policy Analyzer.

        Use it for "can X access Y", "why does X have access to Y", "through which group". Repeat
        `answer` as is: `granted`, `conditional` (depends on an IAM condition), `no_path_found` (no
        allow-policy path; deny policies not evaluated) or `unknown` (partial analysis: never say
        "no access"). Give the path (role, granted_on, via_groups) and its evidence_url, and the
        `not_checked` limits. Each call spends one of 20 Policy Analyzer queries per organization per
        day: call it once per question, never in a loop over projects or principals; to list who has
        access to something, use list_access.
        """
        check = _answer(lambda: services().check_access(principal, resource, permissions or ()))
        return payloads.access_check(check)

    @server.tool(annotations=_READ_ONLY, structured_output=True)
    def bigquery_costs(
        since: Annotated[str, Field(description="Look-back window ending now, up to 180 days: 24h, 7d, 30d.")] = "30d",
        top: Annotated[int, Field(ge=1, le=100, description="Projects, principals and jobs returned.")] = 10,
        regions: Annotated[
            list[str] | None,
            Field(
                description="Regions to read: eu, us, europe-west1. Empty means the locations of the "
                "organization's datasets, plus the US and EU multi-regions."
            ),
        ] = None,
    ) -> dict[str, Any]:
        """What BigQuery costs across the organization: the projects, principals and query jobs that
        billed the most, from INFORMATION_SCHEMA.JOBS_BY_ORGANIZATION.

        `estimated_usd` is an estimate at the on-demand list price: say so, with `price_note`; jobs on
        a reservation are paid in slots (`slot_hours`), not bytes. Give each job's `console_url`; the
        query text is not returned. `region_errors` or `complete: false` means costs are missing: say
        which regions. To see what changed before a cost rise, call list_changes on the project.
        """
        report = _answer(lambda: services().bigquery_costs(_since(since, clock), top, regions or ()))
        return payloads.bigquery_costs(report)

    @server.tool(annotations=_READ_ONLY, structured_output=True)
    def find_waste(
        max_calls: Annotated[
            int, Field(ge=1, le=5000, description="Recommender calls at most; the free quota is 100 a minute.")
        ] = 90,
        unattended: Annotated[bool, Field(description="Include the unattended projects (one call).")] = True,
        top: Annotated[int, Field(ge=1, le=200, description="Recommendations returned, largest saving first.")] = 50,
    ) -> dict[str, Any]:
        """What runs for nothing across the organization: Google's open recommendations to remove idle
        VMs, disks, IP addresses, images and Cloud SQL instances, shrink oversized ones, change the
        Cloud Run CPU allocation, and reclaim unattended projects.

        `monthly_saving` is Google's estimate at list price: say so, with `saving_note`; most
        recommendations carry none (an unattended project), never present that as zero. They are to
        check, never applied: give each `console_url`. `not_read` or `over_budget` means
        recommendations are missing: say which, never "nothing to clean up". Call it once per question.
        """
        report = _answer(lambda: services().waste(max_calls, unattended))
        return payloads.waste(report, max_items=top)

    @server.tool(annotations=_READ_ONLY, structured_output=True)
    def morning_brief(
        since: Window = "24h",
        team: Annotated[
            str | None,
            Field(description="Only this team of the ownership file (ORBEE_OWNERS); empty means every team."),
        ] = None,
        max_failures: Annotated[int, Field(ge=1, le=100, description="Failure groups shown per team.")] = 10,
    ) -> dict[str, Any]:
        """The morning brief: what failed, what changed and which changes are sensitive (IAM policies,
        service account keys, custom roles, organization policies, firewall rules), per team of the
        ownership file, or for the whole organization without one.

        Use it for "anything I should know this morning?", "what happened overnight?", "anything for
        team X?". Report per team: its top failures with their evidence_url, every sensitive change with
        its actor, then the change counts. `quiet_teams` had nothing; `unassigned` is what no team owns,
        never to be dropped. Then go deeper with investigate_incident on a failing workload.
        """
        report = _answer(lambda: services().brief(_since(since, clock), team))
        return payloads.brief(report, max_failures=max_failures)

    return server


def _incident_app(services: Callable[..., Services], clock: Callable[[], datetime]) -> Apps:
    """`investigate_incident` with its page: shown in the conversation by the MCP Apps hosts."""
    apps = Apps()
    apps.add_html_resource(
        incident_app.VIEW_URI,
        incident_app.VIEW_HTML,
        name="incident",
        title="Orbee incident",
        description="The incident timeline, leads, failures and access, as rendered by Orbee.",
    )

    @apps.tool(resource_uri=incident_app.VIEW_URI, annotations=_READ_ONLY)
    def investigate_incident(
        project: Annotated[str, Field(description="The project where it fails.")],
        workload: Annotated[
            str | None,
            Field(description="Only this workload: a Cloud Run service or job, a Composer environment, a principal."),
        ] = None,
        since: Annotated[str, Field(description="How far back to look for failures: 30m, 24h, 7d.")] = "24h",
        lookback: Annotated[
            str, Field(description="How far before the start of the episode to look for changes.")
        ] = "1h",
        at: Annotated[
            datetime | None,
            Field(description="Investigate the episode at this time (ISO 8601, UTC) instead of the latest one."),
        ] = None,
        related_projects: Annotated[
            list[str] | None,
            Field(
                description="Also read the changes of these projects: a project of shared secrets or databases. The "
                "Shared VPC host of the project is found and read on its own (shared_vpc_host), and the folders "
                "and organization above are always read."
            ),
        ] = None,
        ctx: Context | None = None,
    ) -> CallToolResult:
        """One incident in one call: the failures of a project (or one workload) split into episodes,
        the changes around the start of the latest episode (or the one at `at`), and the changes
        ranked as leads, on a timeline. `episodes` lists the others: call again with `at` for one.

        `episodes[].top_lead` is the best lead of every episode: read them all before saying that no
        change preceded the failures; the latest episode is often a small aftershock of an earlier one.
        Prefer it to list_failures + list_changes when asked what happened to a service. Leads follow
        `lead_rule` and are hypotheses: report the strongest with its evidence_url and its reason,
        never as a proven cause. `not_checked` lists what the answer does not cover: say it when no
        strong lead is found, and suggest the related projects to read (shared secrets...). Find the
        project and workload first with list_failures if unknown. A `possible` lead is not a strong one:
        keep the strength the tool gives when you report it.
        """
        if at is not None and at.tzinfo is None:
            at = at.replace(tzinfo=UTC)  # a time without offset is read as UTC, like every answer
        report = _answer(
            lambda: services().investigate_incident(
                project, _since(since, clock), workload, parse_window(lookback), at, related_projects or ()
            )
        )
        payload = payloads.incident(report)
        # The page goes to MCP Apps hosts only, in `_meta`: kept out of the model's context.
        page = render.incident_html(report, version("orbee")) if ctx is not None and client_supports_apps(ctx) else None
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(payload, indent=2))],
            structured_content=payload,
            _meta={incident_app.PAGE_META_KEY: page} if page is not None else None,
        )

    return apps


def serve() -> None:
    """Run the server over stdio with the GCP adapters. Settings are read on the first tool call."""

    @cache
    def services(audit_source: AuditSource | None = None) -> Services:
        return gcp_services(load_settings(), audit_source)

    build_server(services, utc_now).run("stdio")


def _answer[T](operation: Callable[[], T]) -> T:
    try:
        return operation()
    except OrbeeError as exc:
        # The client shows it as a tool error: never an empty answer for a failed source.
        raise ToolError(str(exc)) from exc


def _since(window: str, clock: Callable[[], datetime]) -> datetime:
    return clock() - parse_window(window)
