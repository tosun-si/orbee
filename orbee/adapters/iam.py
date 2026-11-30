"""Which permissions the caller holds, with testIamPermissions: Resource Manager and BigQuery.

testIamPermissions needs no permission of its own and reads nothing: it is the cheapest way to
know, before a real read fails, what is missing.
"""

from __future__ import annotations

from collections.abc import Sequence

from google.api_core.exceptions import Forbidden, GoogleAPICallError, NotFound
from google.cloud import bigquery, resourcemanager_v3

from orbee.adapters._errors import reason
from orbee.core.errors import SourceUnavailableError
from orbee.core.permissions import Target


class GcpPermissionChecker:
    def __init__(
        self,
        organizations: resourcemanager_v3.OrganizationsClient,
        folders: resourcemanager_v3.FoldersClient,
        projects: resourcemanager_v3.ProjectsClient,
        bigquery_client: bigquery.Client,
    ) -> None:
        self._clients = {"organizations": organizations, "folders": folders, "projects": projects}
        self._bigquery = bigquery_client

    @property
    def description(self) -> str:
        return "testIamPermissions (Resource Manager, BigQuery) with your Application Default Credentials"

    def held(self, target: Target, resource: str, permissions: Sequence[str]) -> list[str]:
        try:
            if target is Target.AUDIT_TABLE:
                response = self._bigquery.test_iam_permissions(resource, list(permissions))
                return list(response.get("permissions", []))
            client = self._clients[resource.split("/", 1)[0]]
            return list(client.test_iam_permissions(resource=resource, permissions=list(permissions)).permissions)
        except NotFound as exc:
            if target is Target.AUDIT_TABLE:
                raise SourceUnavailableError(
                    f"{resource} not found: is the org-setup module applied, and has the sink exported any entry yet?"
                ) from exc
            raise SourceUnavailableError(f"{resource} not found") from exc
        except Forbidden as exc:
            # Resource Manager answers 403 for a resource that does not exist or that you cannot see.
            raise SourceUnavailableError(f"{resource} does not exist or is not visible to you") from exc
        except GoogleAPICallError as exc:
            raise SourceUnavailableError(f"checking the permissions on {resource} failed: {reason(exc)}") from exc
