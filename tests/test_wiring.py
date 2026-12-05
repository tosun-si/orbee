from __future__ import annotations

from datetime import timedelta

import google.auth
import pytest
from google.auth.exceptions import DefaultCredentialsError, RefreshError

from orbee.core.errors import ConfigurationError
from orbee.core.failures import NO_FAILURE_FILTER
from orbee.settings import Settings
from orbee.wiring import gcp_services, utc_now


class _ExpiredCredentials:
    def refresh(self, request) -> None:
        raise RefreshError("Reauthentication is needed.")


class TestCredentials:
    @pytest.mark.parametrize(
        ("default", "message"),
        [
            # --- Case 1: no credentials on the machine ---
            (DefaultCredentialsError("not found"), "no Google credentials found"),
            # --- Case 2: credentials whose login expired ---
            (None, "expired or need a new login"),
        ],
    )
    def test_given_unusable_credentials_when_reading_then_fails_with_the_login_command(
        self, monkeypatch, default: Exception | None, message: str
    ) -> None:
        # given
        def fake_default(scopes=None):
            if default is not None:
                raise default
            return _ExpiredCredentials(), "platform"

        monkeypatch.setattr(google.auth, "default", fake_default)
        services = gcp_services(Settings(project="platform"))

        # when / then
        with pytest.raises(ConfigurationError, match=message) as caught:
            services.list_failures(utc_now() - timedelta(hours=1), ["solis-dev"], 10, NO_FAILURE_FILTER)
        assert "gcloud auth application-default login" in str(caught.value)
