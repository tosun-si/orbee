from __future__ import annotations

from pydantic import ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from orbee.core.changes import AuditSource
from orbee.core.errors import ConfigurationError

SETUP_URL = "https://tosun-si.github.io/orbee/start/installation/"

_HINTS = {
    "ORBEE_PROJECT": "the project Orbee's API calls are billed to, e.g. ORBEE_PROJECT=my-platform-tools",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ORBEE_")

    project: str
    """Project Orbee's API calls are billed to; with the bigquery audit source, it hosts the dataset."""

    audit_source: AuditSource = AuditSource.LOGGING
    """Where `orbee changes` and `orbee coverage` read the audit logs; --source overrides it."""

    audit_dataset: str = "orbee_audit"
    """Dataset the org-setup log sink writes the Admin Activity audit logs to (bigquery audit source)."""

    parent: str | None = None
    """Organization or folder Orbee covers (`organizations/123`, `folders/456`, or the organization number).

    Needed by `orbee coverage`, and by `orbee failures` without --project.
    """

    internal_domains: str | None = None
    """Comma-separated domains of the organization (`example.com,example.fr`), for `orbee access`.

    Members of other domains are flagged as external. Default: the organization's primary domain.
    """

    owners: str | None = None
    """TOML file mapping teams to projects and workloads, for `orbee brief` per team; --owners overrides it."""

    max_bytes_billed: int = 5 * 1024**3
    """Upper bound on the bytes a single BigQuery query may scan: a query above it fails instead of costing."""


def load_settings() -> Settings:
    try:
        return Settings()  # values come from the environment
    except ValidationError as exc:
        names = [f"ORBEE_{str(error['loc'][0]).upper()}" for error in exc.errors()]
        details = "; ".join(f"{name}: {_HINTS[name]}" if name in _HINTS else name for name in names)
        raise ConfigurationError(f"missing or invalid settings: {details}. Setup: {SETUP_URL}") from exc
