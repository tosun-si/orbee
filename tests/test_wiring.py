from __future__ import annotations

from datetime import timedelta

import google.auth
import pytest
from google.auth.exceptions import DefaultCredentialsError, RefreshError

from orbee.core.errors import ConfigurationError
from orbee.core.failures import NO_FAILURE_FILTER
from orbee.settings import SETUP_URL, Settings, load_settings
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


class TestSettings:
    def test_given_no_project_when_loading_then_says_what_it_is_and_where_to_set_it_up(self, monkeypatch) -> None:
        # given: a first run, nothing configured
        for name in ("ORBEE_PROJECT", "ORBEE_PARENT"):
            monkeypatch.delenv(name, raising=False)

        # when / then
        with pytest.raises(ConfigurationError) as raised:
            load_settings()
        assert "ORBEE_PROJECT: the project Orbee's API calls are billed to" in str(raised.value)
        assert SETUP_URL in str(raised.value) and ".envrc.example" not in str(raised.value)
