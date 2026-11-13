"""Outbound ports: what the operations need from the outside world. Adapters live in orbee.adapters."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from orbee.core.changes import ChangeEvent
from orbee.core.failures import Failure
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


class FailureSource(Protocol):
    """Reads the error entries workloads write to their logs, one project at a time. Read-only."""

    @property
    def description(self) -> str:
        """Where the failures come from, shown with every answer."""
        ...

    def list_failures(self, project: str, since: datetime, until: datetime, limit: int) -> list[Failure]:
        """At most `limit` error entries of `project` in [since, until), most recent first.

        Raises SourceUnavailableError when the project's logs cannot be read.
        """
        ...
