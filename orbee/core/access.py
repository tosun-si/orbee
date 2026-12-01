"""Who has access: the IAM bindings of an organization or folder, its projects and their resources."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from orbee.core.errors import InvalidScopeError

_PUBLIC_MEMBERS = ("allUsers", "allAuthenticatedUsers")
_BASIC_ROLES = ("roles/owner", "roles/editor")
_PEOPLE = ("user", "group")


@dataclass(frozen=True, slots=True)
class Binding:
    """One member holding one role on one resource.

    `resource` is the full resource name (`//cloudresourcemanager.googleapis.com/projects/p`,
    `//storage.googleapis.com/my-bucket`...), `project_id` the project it belongs to, None for
    the organization and folders. `condition` is the IAM condition title or expression, if any.
    """

    resource: str
    asset_type: str
    project_id: str | None
    role: str
    member: str
    condition: str | None = None

    @property
    def member_type(self) -> str:
        """`user`, `group`, `serviceAccount`, `domain`, `allUsers`, `principal`..."""
        return self.member.split(":", 1)[0]

    @property
    def member_domain(self) -> str | None:
        """The domain of a user, group or domain member; None for the others."""
        if self.member_type == "domain":
            return self.member.split(":", 1)[1].lower()
        if self.member_type in _PEOPLE and "@" in self.member:
            return self.member.rsplit("@", 1)[1].lower()
        return None


class Risk(StrEnum):
    PUBLIC = "public"
    """Granted to allUsers or allAuthenticatedUsers: anyone, or anyone with a Google account."""
    BASIC_ROLE = "basic_role"
    """Owner or editor granted to a person or a group: thousands of permissions, rarely intended."""
    EXTERNAL = "external"
    """Granted to a user, group or domain outside the organization's domains."""


def risks(binding: Binding, internal_domains: Iterable[str]) -> tuple[Risk, ...]:
    """The risks a binding carries. External is reported only when the internal domains are known."""
    found = []
    if binding.member in _PUBLIC_MEMBERS:
        found.append(Risk.PUBLIC)
    if binding.role in _BASIC_ROLES and binding.member_type in _PEOPLE:
        found.append(Risk.BASIC_ROLE)
    domains = {domain.lower() for domain in internal_domains}
    domain = binding.member_domain
    if domains and domain is not None and domain not in domains:
        found.append(Risk.EXTERNAL)
    return tuple(found)


@dataclass(frozen=True, slots=True)
class AccessFilter:
    """Narrows the bindings to those whose member, role and resource contain these texts (any case)."""

    member: str | None = None
    role: str | None = None
    resource: str | None = None

    def __post_init__(self) -> None:
        for field_name in ("member", "role", "resource"):
            value = getattr(self, field_name)
            if value is not None and not value.strip():
                raise InvalidScopeError(f"the {field_name} filter must not be blank")

    @property
    def is_empty(self) -> bool:
        return self.member is None and self.role is None and self.resource is None

    def matches(self, binding: Binding) -> bool:
        return all(
            expected is None or expected.lower() in value.lower()
            for expected, value in (
                (self.member, binding.member),
                (self.role, binding.role),
                (self.resource, binding.resource),
            )
        )


NO_ACCESS_FILTER = AccessFilter()


@dataclass(frozen=True, slots=True)
class Grant:
    binding: Binding
    risks: tuple[Risk, ...] = ()


@dataclass(frozen=True, slots=True)
class AccessReport:
    """Bindings plus what is needed to interpret them: source, parent, freshness, completeness.

    `internal_domains` decide what is external; empty means external access is not assessed.
    `truncated` means bindings past the limit are missing: absent is not proof of no access.
    """

    source: str
    parent: str
    collected_at: datetime
    grants: tuple[Grant, ...]
    truncated: bool
    match: AccessFilter = NO_ACCESS_FILTER
    internal_domains: frozenset[str] = frozenset()
    risky_only: bool = False

    @property
    def complete(self) -> bool:
        return not self.truncated
