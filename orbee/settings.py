from __future__ import annotations

from pydantic import ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from orbee.core.errors import ConfigurationError


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ORBEE_")

    project: str
    """Project that hosts the Orbee dataset; BigQuery jobs run, and are billed, there."""

    audit_dataset: str = "orbee_audit"
    """Dataset the org-setup log sink writes the Admin Activity audit logs to."""

    parent: str | None = None
    """Organization or folder Orbee covers (`organizations/123`, `folders/456`, or the organization number).

    Needed by `orbee coverage`, and by `orbee failures` without --project.
    """

    max_bytes_billed: int = 5 * 1024**3
    """Upper bound on the bytes a single BigQuery query may scan: a query above it fails instead of costing."""


def load_settings() -> Settings:
    try:
        return Settings()  # values come from the environment
    except ValidationError as exc:
        names = ", ".join(f"ORBEE_{str(error['loc'][0]).upper()}" for error in exc.errors())
        raise ConfigurationError(f"missing or invalid settings: {names} (see .envrc.example)") from exc
