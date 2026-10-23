"""Outbound ports: what the operations need from the outside world. Adapters live in orbee.adapters."""

from __future__ import annotations

from typing import Protocol

from orbee.core.changes import ChangeEvent
from orbee.core.scope import Scope


class AuditEventSource(Protocol):
    """Reads the changes made to the platform. Read-only."""

    @property
    def description(self) -> str:
        """Where the events come from, shown with every answer (e.g. `BigQuery my-project.orbee_audit`)."""
        ...

    def list_changes(self, scope: Scope, limit: int) -> list[ChangeEvent]:
        """At most `limit` changes in the scope, most recent first. Raises SourceUnavailableError."""
        ...
