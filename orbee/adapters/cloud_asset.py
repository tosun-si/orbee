"""IAM bindings of a whole organization or folder from Cloud Asset Inventory: one search, no per-project call.

`searchAllIamPolicies` returns the policy of every resource below the scope that has one: the
organization, folders, projects and resources such as buckets, datasets or secrets. The query
narrows the policies at the source; the bindings are then filtered exactly with AccessFilter.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import cache
from typing import Any

from google.api_core.exceptions import Forbidden, GoogleAPICallError, InvalidArgument, NotFound

from orbee.adapters._errors import reason
from orbee.core.access import AccessFilter, Binding
from orbee.core.errors import SourceUnavailableError

_PAGE_SIZE = 500


def build_policy_query(match: AccessFilter) -> str:
    """Cloud Asset query: `policy:` searches members and roles, `resource:` the resource name."""
    terms = [f"policy:{_quote(value)}" for value in (match.member, match.role) if value is not None]
    if match.resource is not None:
        terms.append(f"resource:{_quote(match.resource)}")
    return " AND ".join(terms)


class CloudAssetIamPolicySource:
    """`search` is AssetServiceClient.search_all_iam_policies; `projects` lists (number, id) pairs."""

    def __init__(
        self,
        search: Callable[..., Any],
        projects: Callable[[], list[tuple[str, str]]],
        organization_domain: Callable[[str], str | None],
    ) -> None:
        self._search = search
        self._projects = cache(lambda: dict(projects()))
        self._organization_domain = organization_domain

    @property
    def description(self) -> str:
        return "Cloud Asset Inventory (IAM policies of the organization, folders, projects and resources)"

    def search_bindings(self, parent: str, match: AccessFilter, limit: int) -> list[Binding]:
        bindings: list[Binding] = []
        # A resource indexed under two asset types (Cloud Functions gen1 and gen2) comes back twice.
        seen: set[tuple[str, str, str, str | None]] = set()
        try:
            results = self._search(
                request={"scope": parent, "query": build_policy_query(match), "page_size": _PAGE_SIZE}
            )
            for result in results:
                for binding in self._bindings(result):
                    key = (binding.resource, binding.role, binding.member, binding.condition)
                    if key in seen:
                        continue
                    seen.add(key)
                    if match.matches(binding):
                        bindings.append(binding)
                        if len(bindings) >= limit:
                            return bindings
        except Forbidden as exc:
            raise SourceUnavailableError(
                f"cannot search the IAM policies under {parent}: you need cloudasset.assets.searchAllIamPolicies "
                f"(roles/cloudasset.viewer) on it, and the Cloud Asset API enabled on ORBEE_PROJECT ({reason(exc)})"
            ) from exc
        except (NotFound, InvalidArgument) as exc:
            raise SourceUnavailableError(f"cannot search the IAM policies under {parent}: {reason(exc)}") from exc
        except GoogleAPICallError as exc:
            raise SourceUnavailableError(f"Cloud Asset Inventory search failed: {reason(exc)}") from exc
        return bindings

    def internal_domains(self, parent: str) -> frozenset[str]:
        try:
            domain = self._organization_domain(parent)
        except GoogleAPICallError:
            return frozenset()
        return frozenset({domain.lower()}) if domain else frozenset()

    def _bindings(self, result: Any) -> list[Binding]:
        project_id = self._project_id(result.project)
        return [
            Binding(
                resource=result.resource,
                asset_type=result.asset_type,
                project_id=project_id,
                role=binding.role,
                member=member,
                condition=_condition(binding),
            )
            for binding in result.policy.bindings
            for member in binding.members
        ]

    def _project_id(self, project: str) -> str | None:
        """`projects/123456` → its project ID; the number itself when the project is not listed."""
        if not project:
            return None
        number = project.removeprefix("projects/")
        return self._projects().get(number, number)


def _condition(binding: Any) -> str | None:
    condition = binding.condition
    if condition is None or not (condition.title or condition.expression):
        return None
    return condition.title or condition.expression


def _quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'
