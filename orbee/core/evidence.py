"""Links to the evidence in the Google Cloud console, so every answer can be checked at the source."""

from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import quote

from orbee.core.changes import ChangeEvent

_LOGS_EXPLORER = "https://console.cloud.google.com/logs/query"


def log_entry_url(event: ChangeEvent) -> str | None:
    """Logs Explorer on the exact audit log entry; None for entries outside a project."""
    if event.project_id is None:
        return None
    return entry_url(event.project_id, event.log_entry_id, event.timestamp)


def entry_url(project_id: str, log_entry_id: str, timestamp: datetime) -> str:
    """Logs Explorer on one log entry of a project, in a two-minute window around it."""
    query = quote(f'insertId="{log_entry_id}"', safe="")
    time_range = f"{_iso(timestamp - timedelta(minutes=1))}%2F{_iso(timestamp + timedelta(minutes=1))}"
    return f"{_LOGS_EXPLORER};query={query};timeRange={time_range}?project={project_id}"


def _iso(moment: datetime) -> str:
    return quote(moment.isoformat(), safe="")
