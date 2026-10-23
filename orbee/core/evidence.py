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
    query = quote(f'insertId="{event.log_entry_id}"', safe="")
    time_range = f"{_iso(event.timestamp - timedelta(minutes=1))}%2F{_iso(event.timestamp + timedelta(minutes=1))}"
    return f"{_LOGS_EXPLORER};query={query};timeRange={time_range}?project={event.project_id}"


def _iso(moment: datetime) -> str:
    return quote(moment.isoformat(), safe="")
