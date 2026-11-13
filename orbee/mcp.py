"""MCP entrypoint: the operations of orbee.service as read-only tools, for any MCP client.

Same `Services` as the CLI, other transport: no operation is implemented twice. Tools return
the payloads of orbee.payloads, so an agent gets the answer contract (source, scope, window,
collection time, completeness) with every fact.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from functools import cache
from importlib.metadata import version
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from orbee import payloads
from orbee.core.errors import OrbeeError
from orbee.core.window import parse_window
from orbee.settings import load_settings
from orbee.wiring import Services, gcp_services, utc_now

INSTRUCTIONS = """\
Orbee answers questions about a Google Cloud organization across its projects: what changed
(Admin Activity audit logs) and what failed (Cloud Composer / Airflow errors). It is read-only.

When you report an answer:
- State its source, its projects, its window (since → until, UTC) and its collected_at.
- Treat `unreachable` projects as unknown, never as healthy, and say so. `complete: false` or
  `truncated: true` means facts may be missing: say which, and narrow the window or the projects.
- A change close in time to a failure is a lead to check, never a proven cause: call it a
  hypothesis and give the evidence_url of both.
- Link facts to their evidence_url so a person can check them in the Google Cloud console.
"""

_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)

Window = Annotated[str, Field(description="Look-back window ending now: 30m, 24h or 7d.")]


def build_server(services: Callable[[], Services], clock: Callable[[], datetime]) -> MCPServer:
    """The Orbee MCP server over `services`: GCP adapters in production, fakes in tests."""
    server = MCPServer(name="orbee", title="Orbee", version=version("orbee"), instructions=INSTRUCTIONS)

    @server.tool(annotations=_READ_ONLY, structured_output=True)
    def list_changes(
        since: Window = "24h",
        projects: Annotated[
            list[str] | None, Field(description="Project IDs; empty means every project the audit sink covers.")
        ] = None,
        limit: Annotated[int, Field(ge=1, le=5000, description="Maximum number of changes returned.")] = 200,
    ) -> dict[str, Any]:
        """What changed on the platform: deployments, IAM and configuration changes, with who made them.

        Reads the Admin Activity audit logs exported to BigQuery for the whole organization or
        folder: one call covers every project. Most recent first; `truncated` tells a cut answer.
        """
        report = _answer(lambda: services().list_changes(_since(since, clock), projects or (), limit))
        return payloads.changes(report)

    @server.tool(annotations=_READ_ONLY, structured_output=True)
    def list_failures(
        projects: Annotated[list[str], Field(min_length=1, description="Project IDs to read, at least one.")],
        since: Window = "24h",
        limit: Annotated[int, Field(ge=1, le=10000, description="Maximum error entries read per project.")] = 500,
    ) -> dict[str, Any]:
        """What failed: Cloud Composer (Airflow) task, DAG import and scheduler errors.

        Read at the source in Cloud Logging, project by project, and grouped per task run
        (every attempt), per broken DAG or per recurring component error. A project whose logs
        cannot be read is listed in `unreachable`: its failures are unknown, not absent.
        """
        report = _answer(lambda: services().list_failures(_since(since, clock), projects, limit))
        return payloads.failures(report)

    return server


def serve() -> None:
    """Run the server over stdio with the GCP adapters. Settings are read on the first tool call."""
    build_server(cache(lambda: gcp_services(load_settings())), utc_now).run("stdio")


def _answer[T](operation: Callable[[], T]) -> T:
    try:
        return operation()
    except OrbeeError as exc:
        # The client shows it as a tool error: never an empty answer for a failed source.
        raise ToolError(str(exc)) from exc


def _since(window: str, clock: Callable[[], datetime]) -> datetime:
    return clock() - parse_window(window)
