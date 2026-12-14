"""Can a principal reach a resource: the paths Policy Analyzer finds, through groups and parents.

Policy Analyzer expands the groups and the resource hierarchy and tells which allow-policy
bindings give the principal a role or permission on the resource. Orbee turns its answer into a
verdict that never says "no" when the analysis could not see everything: a path not found in an
incomplete analysis is unknown, never denied.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from orbee.core.errors import InvalidScopeError

_RESOURCE_MANAGER = "//cloudresourcemanager.googleapis.com/"
_CONTAINERS = ("organizations/", "folders/", "projects/")
_MEMBER_TYPES = ("user", "group", "serviceAccount", "domain", "principal", "principalSet")

LIMITS = (
    "allow policies only: IAM deny policies and principal access boundaries are not evaluated",
    "IAM conditions that depend on the request (time, resource name, tags) are reported, not decided",
    "access gained by impersonating a service account is not followed",
    "the policies of resources inside the one asked (a bucket or a dataset in a project) are not read: "
    "ask on that resource itself",
)
"""What a Policy Analyzer answer never covers, stated with every answer."""


def parse_principal(value: str) -> str:
    """`user:a@x.com`, `group:…`, `serviceAccount:…`, `domain:…`; a bare email gets its type."""
    principal = value.strip()
    if not principal:
        raise InvalidScopeError("the principal must not be blank")
    kind, sep, rest = principal.partition(":")
    if sep:
        if kind not in _MEMBER_TYPES or not rest:
            raise InvalidScopeError(
                f"invalid principal {value!r}: expected user:, group:, serviceAccount: or domain: "
                "then an email or domain"
            )
        return principal
    if "@" not in principal:
        raise InvalidScopeError(f"invalid principal {value!r}: expected an email, e.g. user:alice@example.com")
    kind = "serviceAccount" if principal.endswith(".gserviceaccount.com") else "user"
    return f"{kind}:{principal}"


def parse_resource(value: str) -> str:
    """A full resource name; `projects/p`, `folders/1` and `organizations/1` are completed."""
    resource = value.strip()
    if resource.startswith("//"):
        return resource
    if resource.startswith(_CONTAINERS) and resource.split("/", 1)[1]:
        return _RESOURCE_MANAGER + resource
    raise InvalidScopeError(
        f"invalid resource {value!r}: expected projects/<id>, folders/<n>, organizations/<n> or a full "
        "resource name such as //storage.googleapis.com/projects/_/buckets/<bucket>"
    )


class Verdict(StrEnum):
    GRANTED = "granted"
    """At least one path without condition, or with a condition evaluated true."""
    CONDITIONAL = "conditional"
    """Paths exist, but each depends on an IAM condition not decided without the request."""
    NO_PATH_FOUND = "no_path_found"
    """The analysis saw every group and policy and found no path: no access through allow policies."""
    UNKNOWN = "unknown"
    """No path found, but the analysis could not see everything: it proves nothing."""


@dataclass(frozen=True, slots=True)
class AccessPath:
    """One binding that gives the principal access: where it sits, to whom, through which groups.

    `granted_on` is the resource holding the binding: the resource itself or a parent.
    `via_groups` runs from the binding's member down to the principal, empty for a direct binding.
    `condition_met` is True or False when Policy Analyzer decided the condition, None otherwise.
    """

    granted_on: str
    role: str
    member: str
    accesses: tuple[str, ...]
    via_groups: tuple[str, ...] = ()
    condition: str | None = None
    condition_met: bool | None = None

    @property
    def conditional(self) -> bool:
        return self.condition is not None and self.condition_met is not True


@dataclass(frozen=True, slots=True)
class AccessAnalysis:
    """What the analyzer returned: the paths, and whether it could see everything."""

    paths: tuple[AccessPath, ...]
    fully_explored: bool
    gaps: tuple[str, ...] = ()
    """Why the analysis is partial: groups or policies it could not read."""


@dataclass(frozen=True, slots=True)
class AccessCheck:
    """The answer to "can `principal` reach `resource`", with the answer contract."""

    source: str
    scope: str
    principal: str
    resource: str
    permissions: tuple[str, ...]
    collected_at: datetime
    analysis: AccessAnalysis

    @property
    def paths(self) -> tuple[AccessPath, ...]:
        return self.analysis.paths

    @property
    def verdict(self) -> Verdict:
        return verdict(self.analysis)

    def is_inherited(self, path: AccessPath) -> bool:
        """True when the binding sits on a parent of the resource, not on the resource itself."""
        return path.granted_on != self.resource


def verdict(analysis: AccessAnalysis) -> Verdict:
    if any(not path.conditional for path in analysis.paths):
        return Verdict.GRANTED
    if any(path.condition_met is not False for path in analysis.paths):
        return Verdict.CONDITIONAL
    return Verdict.NO_PATH_FOUND if analysis.fully_explored else Verdict.UNKNOWN


def group_chain(member: str, principal: str, edges: Iterable[tuple[str, str]]) -> tuple[str, ...] | None:
    """The groups from `member` down to `principal` along (group, member) edges, both ends excluded
    except `member` itself when it is a group: `group:a` → `group:b` → `user:x` gives (a, b).

    Empty when `member` is the principal; None when no chain links them (the analyzer then matched
    the principal another way, e.g. a domain member).
    """
    if _same(member, principal):
        return ()
    children: dict[str, list[str]] = {}
    for parent, child in edges:
        children.setdefault(_node(parent), []).append(child)
    queue: list[tuple[str, tuple[str, ...]]] = [(member, (member,))]
    seen = {_node(member)}
    while queue:
        node, chain = queue.pop(0)
        for child in children.get(_node(node), []):
            if _same(child, principal):
                return chain
            if _node(child) not in seen:
                seen.add(_node(child))
                queue.append((child, (*chain, _with_type(child))))
    return None


def _node(name: str) -> str:
    """Edges and members name a principal with or without its `type:` prefix."""
    return name.partition(":")[2].lower() if ":" in name else name.lower()


def _same(a: str, b: str) -> bool:
    return _node(a) == _node(b)


def _with_type(name: str) -> str:
    return name if ":" in name else f"group:{name}"


def short_resource(name: str) -> str:
    """`//cloudresourcemanager.googleapis.com/projects/p` → `projects/p`; other names without `//`."""
    return name.removeprefix(_RESOURCE_MANAGER).removeprefix("//")


def answer(check: AccessCheck) -> str:
    """One sentence an agent or a person can repeat as is, never stronger than the analysis."""
    who, what = check.principal, short_resource(check.resource)
    access = " or ".join(check.permissions) if check.permissions else "a role"
    found = check.verdict
    if found is Verdict.GRANTED:
        granting = [path for path in check.paths if not path.conditional]
        others = f" (and {_count(len(granting) - 1, 'other path')})" if len(granting) > 1 else ""
        return f"{who} has {access} on {what}: {describe(granting[0], check)}{others}."
    if found is Verdict.CONDITIONAL:
        path = next(path for path in check.paths if path.condition_met is not False)
        return (
            f"{who} has {access} on {what} only under an IAM condition ({path.condition}): "
            f"{describe(path, check)}. Whether it applies depends on the request."
        )
    if found is Verdict.NO_PATH_FOUND:
        return (
            f"No path found: no allow-policy binding under {check.scope} gives {who} {access} on {what}, "
            "directly, through a group or from a parent. Deny policies were not evaluated."
        )
    gaps = "; ".join(check.analysis.gaps) or "partial"
    return (
        f"Unknown: no path found, but the analysis could not see everything ({gaps}). "
        f"It does not prove that {who} has no {access} on {what}."
    )


def describe(path: AccessPath, check: AccessCheck) -> str:
    """`roles/x on projects/p (inherited from organizations/1) through group:a → group:b`."""
    text = f"{path.role} granted on {short_resource(path.granted_on)}"
    if check.is_inherited(path):
        text += " (inherited)"
    if path.via_groups:
        text += " through " + " → ".join(path.via_groups)
    elif path.member != check.principal:
        text += f" through {path.member}"
    return text


def _count(n: int, singular: str) -> str:
    return f"{n} {singular}" if n == 1 else f"{n} {singular}s"
