"""Effective access from Policy Analyzer (Cloud Asset Inventory analyzeIamPolicy): one query per question.

The analyzer expands the groups (with `groups.read` in Google Workspace or Cloud Identity) and
the resource hierarchy, and names the allow-policy bindings that give the principal access.
Its free tier is 20 queries per organization per day, shared by every Policy Analyzer tool:
Orbee sends one query per explicit question, never one per project or in a loop.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from google.api_core.exceptions import Forbidden, GoogleAPICallError, InvalidArgument, NotFound, ResourceExhausted

from orbee.adapters._errors import reason
from orbee.core.effective_access import AccessAnalysis, AccessPath, group_chain
from orbee.core.errors import SourceUnavailableError

_TIMEOUT_SECONDS = 60
_PUBLIC_MEMBERS = ("allUsers", "allAuthenticatedUsers")
_TRUE, _FALSE = 1, 2
"""ConditionEvaluation.EvaluationValue: TRUE and FALSE; CONDITIONAL (3) and unspecified are undecided."""

QUOTA_MESSAGE = (
    "the Policy Analyzer quota is used up: 20 analyses per organization per day without Security Command "
    "Center Premium or Enterprise, shared by every Policy Analyzer tool. Nothing is concluded about this access: "
    "try again tomorrow, or answer with `orbee access` (direct bindings only)"
)


class PolicyAnalyzerAccessSource:
    """`analyze` is AssetServiceClient.analyze_iam_policy."""

    def __init__(self, analyze: Callable[..., Any]) -> None:
        self._analyze = analyze

    @property
    def description(self) -> str:
        return "Policy Analyzer (Cloud Asset Inventory analyzeIamPolicy: groups and parents expanded)"

    def analyze(self, scope: str, principal: str, resource: str, permissions: Sequence[str]) -> AccessAnalysis:
        query: dict[str, Any] = {
            "scope": scope,
            "resource_selector": {"full_resource_name": resource},
            "identity_selector": {"identity": principal},
            "options": {"expand_groups": True, "output_group_edges": True},
        }
        if permissions:
            query["access_selector"] = {"permissions": list(permissions)}
        try:
            response = self._analyze(
                request={"analysis_query": query, "execution_timeout": {"seconds": _TIMEOUT_SECONDS}}
            )
        except ResourceExhausted as exc:
            raise SourceUnavailableError(f"{QUOTA_MESSAGE} ({reason(exc)})") from exc
        except Forbidden as exc:
            raise SourceUnavailableError(
                f"cannot analyze the IAM policies under {scope}: you need cloudasset.assets.analyzeIamPolicy, "
                "cloudasset.assets.searchAllResources and cloudasset.assets.searchAllIamPolicies "
                f"(roles/cloudasset.viewer) on it, and the Cloud Asset API enabled on ORBEE_PROJECT ({reason(exc)})"
            ) from exc
        except (NotFound, InvalidArgument) as exc:
            raise SourceUnavailableError(f"cannot analyze the access to {resource}: {reason(exc)}") from exc
        except GoogleAPICallError as exc:
            raise SourceUnavailableError(f"Policy Analyzer failed: {reason(exc)}") from exc
        return _analysis(response, principal)


def _analysis(response: Any, principal: str) -> AccessAnalysis:
    main = response.main_analysis
    paths: list[AccessPath] = []
    gaps = [_state(error) for error in main.non_critical_errors]
    for result in main.analysis_results:
        binding = result.iam_binding
        edges = [(edge.source_node, edge.target_node) for edge in result.identity_list.group_edges]
        member, chain = _member(list(binding.members), principal, edges)
        gaps += [
            f"{identity.name}: {_state(identity.analysis_state)}"
            for identity in result.identity_list.identities
            if identity.analysis_state.code
        ]
        for acl in result.access_control_lists:
            gaps += [
                f"{access.role or access.permission}: {_state(access.analysis_state)}"
                for access in acl.accesses
                if access.analysis_state.code
            ]
            path = AccessPath(
                granted_on=result.attached_resource_full_name,
                role=binding.role,
                member=member,
                accesses=tuple(access.role or access.permission for access in acl.accesses),
                via_groups=chain,
                condition=_condition(binding),
                condition_met=_evaluation(acl.condition_evaluation),
            )
            if path not in paths:
                paths.append(path)
    fully_explored = bool(response.fully_explored and main.fully_explored)
    return AccessAnalysis(paths=tuple(paths), fully_explored=fully_explored, gaps=tuple(dict.fromkeys(gaps)))


def _member(members: list[str], principal: str, edges: list[tuple[str, str]]) -> tuple[str, tuple[str, ...]]:
    """The member of the binding that leads to the principal, and the groups in between."""
    for member in members:
        chain = group_chain(member, principal, edges)
        if chain is not None:
            return member, chain
    # Matched without a group edge: a domain, allUsers or allAuthenticatedUsers member.
    domain = principal.rpartition("@")[2].lower()
    for member in members:
        if member.lower() == f"domain:{domain}" or member in _PUBLIC_MEMBERS:
            return member, ()
    return (members[0] if members else principal), ()


def _evaluation(evaluation: Any) -> bool | None:
    value = int(evaluation.evaluation_value) if evaluation is not None else 0
    return True if value == _TRUE else False if value == _FALSE else None


def _condition(binding: Any) -> str | None:
    condition = binding.condition
    if condition is None or not (condition.title or condition.expression):
        return None
    return condition.title or condition.expression


def _state(state: Any) -> str:
    return state.cause or f"analysis error {int(state.code)}"
