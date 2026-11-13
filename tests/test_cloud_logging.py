from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import InternalServerError, NotFound, PermissionDenied

from orbee.adapters.cloud_logging import (
    COMPOSER_LOGS,
    CloudLoggingComposerFailureSource,
    build_composer_failures_filter,
    to_failure,
)
from orbee.core.errors import SourceUnavailableError
from orbee.core.failures import FailureKind, TaskRef
from tests.conftest import NOW


def _entry(labels: dict[str, str] | None = None, payload: object = "Task failed with exception", log="airflow-worker"):
    return SimpleNamespace(
        timestamp=NOW,
        log_name=f"projects/solis-dev/logs/{log}",
        insert_id="abc123",
        labels=labels,
        payload=payload,
        resource=SimpleNamespace(
            type="cloud_composer_environment",
            labels={"project_id": "solis-dev", "environment_name": "composer-dev", "location": "europe-west1"},
        ),
    )


class _FailingClient:
    def __init__(self, error: Exception) -> None:
        self._error = error

    def list_entries(self, **_: object):
        raise self._error


class TestBuildComposerFailuresFilter:
    def test_given_window_when_building_then_bounds_it_and_keeps_errors_of_airflow_logs_only(self) -> None:
        # when
        query = build_composer_failures_filter(NOW - timedelta(hours=1), NOW)

        # then
        assert 'resource.type="cloud_composer_environment"' in query
        assert "severity>=ERROR" in query
        assert 'timestamp>="2026-10-24T07:00:00+00:00"' in query
        assert 'timestamp<"2026-10-24T08:00:00+00:00"' in query
        assert all(f'log_id("{log}")' in query for log in COMPOSER_LOGS)


class TestToFailure:
    def test_given_task_log_entry_when_mapping_then_reads_dag_task_run_and_try_from_labels(self) -> None:
        # given
        labels = {
            "workflow": "sales_daily",
            "task-id": "load_orders",
            "execution-date": "2026-10-24T00:00:00+00:00",
            "try-number": "2",
        }

        # when
        failure = to_failure("solis-dev", _entry(labels))

        # then
        assert failure.task == TaskRef("sales_daily", "load_orders", "2026-10-24T00:00:00+00:00", 2)
        assert (failure.workload, failure.location, failure.source_log) == (
            "composer-dev",
            "europe-west1",
            "airflow-worker",
        )

    def test_given_scheduler_entry_with_json_payload_when_mapping_then_reads_its_message(self) -> None:
        # when
        failure = to_failure("solis-dev", _entry(None, {"message": "Broken DAG: sales.py"}, log="airflow-scheduler"))

        # then
        assert (failure.kind, failure.message) == (FailureKind.DAG_IMPORT, "Broken DAG: sales.py")


class TestCloudLoggingComposerFailureSource:
    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            # --- Case 1: missing role ---
            (PermissionDenied("denied"), "roles/logging.viewer"),
            # --- Case 2: unknown project ---
            (NotFound("missing"), "not found"),
            # --- Case 3: any other API failure ---
            (InternalServerError("boom"), "failed"),
        ],
    )
    def test_given_api_error_when_listing_then_raises_source_unavailable(self, error: Exception, expected: str) -> None:
        # given
        source = CloudLoggingComposerFailureSource(_FailingClient(error))

        # when / then
        with pytest.raises(SourceUnavailableError, match=expected):
            source.list_failures("solis-dev", NOW - timedelta(hours=1), NOW, limit=10)
