"""The Shared VPC host of a project, from Compute Engine (projects.getXpnHost): one call per incident.

A service project runs on the network of its host: a firewall rule, a route or a subnet changed
there breaks the workloads of every attached project, and that change is not in their audit logs.
Read over REST: one GET does not justify the Compute client library.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from orbee.core.errors import SourceUnavailableError

COMPUTE_API = "https://compute.googleapis.com/compute/v1"
_TIMEOUT_SECONDS = 30
_DISABLED = ("accessNotConfigured", "SERVICE_DISABLED")


class ComputeSharedVpcSource:
    """`get(url, timeout)` is an authorized GET (google.auth AuthorizedSession.get)."""

    def __init__(self, get: Callable[..., Any]) -> None:
        self._get = get

    @property
    def description(self) -> str:
        return "Compute Engine (projects.getXpnHost)"

    def host_project(self, project: str) -> str | None:
        """The host project, None when `project` is not a Shared VPC service project.

        Compute off on the project means no Shared VPC: a project needs it on to be attached.
        """
        try:
            response = self._get(f"{COMPUTE_API}/projects/{project}/getXpnHost", timeout=_TIMEOUT_SECONDS)
        except Exception as exc:  # transport errors: requests, google.auth refresh
            raise SourceUnavailableError(f"reading the Shared VPC host of {project} failed: {exc}") from exc
        body = _json(response)
        if response.status_code == 204 or (response.status_code == 200 and not body.get("name")):
            return None
        if response.status_code == 200:
            return str(body["name"])
        error = body.get("error") or {}
        message = error.get("message") or response.text or f"HTTP {response.status_code}"
        if response.status_code == 403 and _reasons(error) & set(_DISABLED):
            return None
        if response.status_code == 403:
            raise SourceUnavailableError(
                f"cannot read the Shared VPC host of {project}: you need compute.projects.get on it "
                f"(roles/compute.networkViewer) ({message})"
            )
        if response.status_code == 404:
            raise SourceUnavailableError(f"project {project} not found by Compute Engine ({message})")
        raise SourceUnavailableError(f"reading the Shared VPC host of {project} failed: {message}")


def _json(response: Any) -> dict[str, Any]:
    if not response.content:
        return {}
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _reasons(error: dict[str, Any]) -> set[str]:
    """`errors[].reason` (accessNotConfigured) and `details[].reason` (SERVICE_DISABLED)."""
    items = [*(error.get("errors") or []), *(error.get("details") or [])]
    return {str(item.get("reason")) for item in items if isinstance(item, dict) and item.get("reason")}
