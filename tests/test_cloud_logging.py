from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from google.api_core.exceptions import InternalServerError, NotFound, PermissionDenied, ResourceExhausted
from google.cloud.audit.audit_log_pb2 import AuditLog, AuthenticationInfo, RequestMetadata
from google.protobuf.any_pb2 import Any as AnyProto
from google.protobuf.struct_pb2 import Struct
from google.rpc.status_pb2 import Status

from orbee.adapters.cloud_logging import COMPOSER_LOGS, CloudLoggingFailureSource, build_failures_filter, to_failure
from orbee.core.failures import BIGQUERY, CLOUD_RUN, COMPOSER, VPC_SC, FailureKind, TaskRef
from tests.conftest import NOW


def _entry(
    resource_type: str,
    resource_labels: dict[str, str],
    log: str,
    *,
    labels: dict[str, str] | None = None,
    payload: Any = None,
    http_request: dict[str, Any] | None = None,
    project: str = "solis-dev",
    minutes_ago: int = 0,
):
    return SimpleNamespace(
        timestamp=NOW - timedelta(minutes=minutes_ago),
        log_name=f"projects/{project}/logs/{log}",
        insert_id="abc123",
        labels=labels,
        payload=payload,
        http_request=http_request,
        resource=SimpleNamespace(type=resource_type, labels={"project_id": project, **resource_labels}),
    )


def _composer_entry(**kwargs: Any):
    log = kwargs.pop("log", "airflow-worker")
    labels = {"environment_name": "composer-dev", "location": "europe-west1"}
    return _entry("cloud_composer_environment", labels, log, **kwargs)


def _run_entry(log: str, **kwargs: Any):
    return _entry("cloud_run_revision", {"service_name": "api", "location": "europe-west1"}, log, **kwargs)


class _Client:
    """Returns, most recent first, the entries of the projects named in resource_names."""

    def __init__(self, entries: list[Any] | None = None, error: Exception | None = None) -> None:
        self._entries = entries or []
        self._error = error
        self.calls: list[list[str]] = []

    def list_entries(self, *, resource_names: list[str], max_results: int, **_: Any):
        self.calls.append([name.removeprefix("projects/") for name in resource_names])
        if self._error:
            raise self._error
        matching = [
            entry for entry in self._entries if f"projects/{entry.resource.labels['project_id']}" in resource_names
        ]
        return iter(sorted(matching, key=lambda entry: entry.timestamp, reverse=True)[:max_results])


class _QuotaClient(_Client):
    """Refuses the first `refusals` reads with the Logging quota error."""

    def __init__(self, entries: list[Any], refusals: int) -> None:
        super().__init__(entries)
        self._refusals = refusals

    def list_entries(self, **kwargs: Any):
        if self._refusals:
            self._refusals -= 1
            raise ResourceExhausted("Quota exceeded for quota metric 'Read requests'")
        return super().list_entries(**kwargs)


def _iam(denied: frozenset[str] = frozenset()):
    return lambda project, permissions: [] if project in denied else permissions


def _requests(project: str, count: int, start: int = 0) -> list[Any]:
    request = {"requestMethod": "GET", "requestUrl": "https://x.run.app/", "status": 503}
    return [
        _run_entry("run.googleapis.com%2Frequests", http_request=request, project=project, minutes_ago=start + n)
        for n in range(count)
    ]


class TestBuildFailuresFilter:
    def test_given_window_when_building_then_bounds_it_and_keeps_errors_only(self) -> None:
        # when
        query = build_failures_filter(NOW - timedelta(hours=1), NOW)

        # then
        assert "severity>=ERROR" in query
        assert 'timestamp>="2026-10-24T07:00:00+00:00"' in query
        assert 'timestamp<"2026-10-24T08:00:00+00:00"' in query

    def test_given_window_when_building_then_reads_cloud_run_and_airflow_logs_of_composer(self) -> None:
        # when
        query = build_failures_filter(NOW - timedelta(hours=1), NOW)

        # then
        assert 'resource.type="cloud_run_revision"' in query
        assert 'resource.type="cloud_run_job"' in query
        assert all(f'log_id("{log}")' in query for log in COMPOSER_LOGS)

    def test_given_a_workload_when_building_then_narrows_every_product_at_the_source(self) -> None:
        # when
        query = build_failures_filter(NOW - timedelta(hours=1), NOW, workload="keycloak")

        # then
        assert 'resource.labels.service_name:"keycloak"' in query
        assert 'resource.labels.environment_name:"keycloak"' in query
        assert 'protoPayload.authenticationInfo.principalEmail:"keycloak"' in query

    def test_given_window_when_building_then_reads_failed_bigquery_jobs_without_their_result_reads(self) -> None:
        # when
        query = build_failures_filter(NOW - timedelta(hours=1), NOW)

        # then
        assert 'log_id("cloudaudit.googleapis.com/data_access")' in query
        assert 'protoPayload.methodName="jobservice.jobcompleted"' in query
        assert 'protoPayload.methodName="google.cloud.bigquery.v2.JobService.InsertJob"' in query
        assert "getqueryresults" not in query

    def test_given_window_when_building_then_reads_enforced_vpc_sc_denials_only(self) -> None:
        # when
        query = build_failures_filter(NOW - timedelta(hours=1), NOW)

        # then: the Policy Denied log, VPC Service Controls entries, dry run left out
        assert 'log_id("cloudaudit.googleapis.com/policy")' in query
        assert '"@type"="type.googleapis.com/google.cloud.audit.VpcServiceControlAuditMetadata"' in query
        assert "NOT protoPayload.metadata.dryRun=true" in query

    def test_given_a_product_when_building_then_reads_only_its_entries(self) -> None:
        # when
        query = build_failures_filter(NOW - timedelta(hours=1), NOW, service=VPC_SC)

        # then
        assert 'log_id("cloudaudit.googleapis.com/policy")' in query
        assert "cloud_run_revision" not in query and "airflow-worker" not in query and "data_access" not in query


class TestToComposerFailure:
    def test_given_task_log_entry_when_mapping_then_reads_dag_task_run_and_try_from_labels(self) -> None:
        # given
        labels = {
            "workflow": "sales_daily",
            "task-id": "load_orders",
            "execution-date": "2026-10-24T00:00:00+00:00",
            "try-number": "2",
        }

        # when
        failure = to_failure(_composer_entry(labels=labels, payload="Task failed with exception"))

        # then
        assert failure.task == TaskRef("sales_daily", "load_orders", "2026-10-24T00:00:00+00:00", 2)
        assert (failure.service, failure.workload, failure.kind) == (COMPOSER, "composer-dev", FailureKind.TASK)

    def test_given_scheduler_entry_with_json_payload_when_mapping_then_reads_its_message(self) -> None:
        # when
        failure = to_failure(_composer_entry(log="airflow-scheduler", payload={"message": "Broken DAG: sales.py"}))

        # then
        assert (failure.kind, failure.message) == (FailureKind.DAG_IMPORT, "Broken DAG: sales.py")


class TestToCloudRunFailure:
    def test_given_5xx_request_log_when_mapping_then_reads_status_and_path_without_query_string(self) -> None:
        # given
        request = {
            "requestMethod": "GET",
            "requestUrl": "https://api-x.a.run.app/orders/12?token=secret",
            "status": 503,
        }

        # when
        failure = to_failure(_run_entry("run.googleapis.com%2Frequests", http_request=request))

        # then
        assert (failure.service, failure.workload, failure.kind) == (CLOUD_RUN, "api", FailureKind.REQUEST)
        assert (failure.http_status, failure.source_log) == (503, "run.googleapis.com/requests")
        assert failure.headline == "HTTP 503 GET /orders/12"
        assert "secret" not in failure.message

    def test_given_system_log_when_mapping_then_reads_a_container_failure(self) -> None:
        # given
        message = "Memory limit of 512 MiB exceeded with 530 MiB used."

        # when
        failure = to_failure(_run_entry("run.googleapis.com%2Fvarlog%2Fsystem", payload=message))

        # then
        assert (failure.kind, failure.message, failure.http_status) == (FailureKind.CONTAINER, message, None)

    def test_given_job_entry_when_mapping_then_reads_job_and_execution(self) -> None:
        # given
        entry = _entry(
            "cloud_run_job",
            {"job_name": "export", "location": "europe-west1"},
            "run.googleapis.com%2Fstderr",
            labels={"run.googleapis.com/execution_name": "export-x7k2p", "run.googleapis.com/task_index": "0"},
            payload={"message": "KeyError: 'id'", "severity": "ERROR"},
        )

        # when
        failure = to_failure(entry)

        # then
        assert (failure.workload, failure.execution, failure.kind) == (
            "export",
            "export-x7k2p",
            FailureKind.JOB_EXECUTION,
        )
        assert failure.message == "KeyError: 'id'"


def _job_entry(payload: Any, job: str = "abc", minutes_ago: int = 0):
    entry = _entry("bigquery_resource", {}, "cloudaudit.googleapis.com%2Fdata_access", payload=payload)
    entry.timestamp = NOW - timedelta(minutes=minutes_ago)
    entry.insert_id = f"{job}-{minutes_ago}"
    return entry


def _refused_job(job: str = "abc") -> dict[str, Any]:
    return {
        "methodName": "google.cloud.bigquery.v2.JobService.InsertJob",
        "resourceName": f"projects/solis-dev/jobs/{job}",
        "authenticationInfo": {"principalEmail": "alice@example.com"},
        "status": {"code": 3, "message": "Cannot query over table 't' without a filter over column(s) 'd'"},
    }


def _completed_job(job: str = "abc") -> AnyProto:
    payload = AnyProto()
    payload.Pack(
        AuditLog(
            method_name="jobservice.jobcompleted",
            resource_name=f"projects/solis-dev/jobs/{job}",
            authentication_info=AuthenticationInfo(principal_email="etl@solis-dev.iam.gserviceaccount.com"),
            status=Status(code=11, message="Cannot add required fields to an existing schema. (field: r)"),
        )
    )
    return payload


class TestToBigQueryFailure:
    def test_given_a_refused_job_when_mapping_then_reads_who_and_the_error(self) -> None:
        # when
        failure = to_failure(_job_entry(_refused_job()))

        # then
        assert (failure.service, failure.kind, failure.workload) == (BIGQUERY, FailureKind.JOB, "alice@example.com")
        assert failure.headline == "Cannot query over table 't' without a filter over column(s) 'd'"
        assert failure.subject == "BigQuery job"

    def test_given_a_failed_job_the_client_could_not_decode_when_mapping_then_reads_its_status(self) -> None:
        # when
        failure = to_failure(_job_entry(_completed_job()))

        # then
        assert failure.workload == "etl@solis-dev.iam.gserviceaccount.com"
        assert failure.message == "Cannot add required fields to an existing schema. (field: r)"


_PERIMETER = "accessPolicies/123/servicePerimeters/data_perimeter"


def _denial_payload() -> dict[str, Any]:
    return {
        "serviceName": "bigquery.googleapis.com",
        "methodName": "google.cloud.bigquery.v2.JobService.InsertJob",
        "resourceName": "projects/482910",
        "authenticationInfo": {"principalEmail": "etl@solis-dev.iam.gserviceaccount.com"},
        "requestMetadata": {"callerIp": "203.0.113.7"},
        "status": {"code": 7, "message": "Request is prohibited by organization's policy."},
        "metadata": {
            "@type": "type.googleapis.com/google.cloud.audit.VpcServiceControlAuditMetadata",
            "violationReason": "NO_MATCHING_ACCESS_LEVEL",
            "securityPolicyInfo": {"servicePerimeterName": _PERIMETER, "organizationId": "123"},
        },
    }


def _denial_entry(payload: Any) -> Any:
    return _entry("audited_resource", {}, "cloudaudit.googleapis.com%2Fpolicy", payload=payload)


class TestToVpcScFailure:
    def test_given_a_refused_request_when_mapping_then_reads_the_perimeter_the_reason_and_who(self) -> None:
        # when
        failure = to_failure(_denial_entry(_denial_payload()))

        # then
        assert (failure.service, failure.kind) == (VPC_SC, FailureKind.DENIED)
        assert failure.workload == "etl@solis-dev.iam.gserviceaccount.com"
        assert (failure.perimeter, failure.subject) == ("data_perimeter", "perimeter data_perimeter")
        assert failure.headline == (
            "NO_MATCHING_ACCESS_LEVEL: bigquery.googleapis.com google.cloud.bigquery.v2.JobService.InsertJob"
        )
        assert failure.message.splitlines()[1:] == ["on projects/482910", "from 203.0.113.7"]
        assert failure.source_log == "cloudaudit.googleapis.com/policy"

    def test_given_an_egress_violation_without_policy_info_when_mapping_then_names_its_perimeter(self) -> None:
        # given
        payload = _denial_payload()
        payload["metadata"] = {
            "violationReason": "RESOURCES_NOT_IN_SAME_SERVICE_PERIMETER",
            "egressViolations": [{"servicePerimeter": _PERIMETER, "targetResource": "projects/999"}],
        }

        # when
        failure = to_failure(_denial_entry(payload))

        # then
        assert failure.perimeter == "data_perimeter"
        assert failure.headline.startswith("RESOURCES_NOT_IN_SAME_SERVICE_PERIMETER: ")

    def test_given_a_refused_request_the_client_could_not_decode_when_mapping_then_reads_its_metadata(self) -> None:
        # given: the raw AuditLog, as the client hands it over when it cannot decode a nested message
        metadata = Struct()
        metadata.update(
            {"violationReason": "NO_MATCHING_ACCESS_LEVEL", "securityPolicyInfo": {"servicePerimeterName": _PERIMETER}}
        )
        payload = AnyProto()
        payload.Pack(
            AuditLog(
                service_name="storage.googleapis.com",
                method_name="google.storage.objects.get",
                authentication_info=AuthenticationInfo(principal_email="alice@example.com"),
                request_metadata=RequestMetadata(caller_ip="198.51.100.4"),
                metadata=metadata,
            )
        )

        # when
        failure = to_failure(_denial_entry(payload))

        # then
        assert (failure.workload, failure.perimeter) == ("alice@example.com", "data_perimeter")
        assert failure.headline == "NO_MATCHING_ACCESS_LEVEL: storage.googleapis.com google.storage.objects.get"
        assert "from 198.51.100.4" in failure.message


class TestCloudLoggingFailureSource:
    def test_given_a_job_in_both_audit_formats_when_reading_then_reports_it_once(self) -> None:
        # given
        entries = [_job_entry(_refused_job("abc"), "abc", 1), _job_entry(_completed_job("abc"), "abc", 2)]
        entries.append(_job_entry(_completed_job("def"), "def", 3))
        source = CloudLoggingFailureSource(_Client(entries), _iam())

        # when
        read = source.read_failures(["solis-dev"], NOW - timedelta(hours=1), NOW, limit=10)

        # then
        assert len(read.failures) == 2

    def test_given_projects_when_reading_then_reads_them_in_batches(self) -> None:
        # given
        client = _Client(_requests("a", 1) + _requests("b", 1) + _requests("c", 1))
        source = CloudLoggingFailureSource(client, _iam(), batch_size=2)

        # when
        read = source.read_failures(["a", "b", "c"], NOW - timedelta(hours=1), NOW, limit=10)

        # then
        assert sorted(client.calls) == [["a", "b"], ["c"]]
        assert sorted(failure.project_id for failure in read.failures) == ["a", "b", "c"]
        assert read.truncated_projects == ()

    def test_given_the_logging_quota_is_exhausted_when_reading_then_waits_and_reads_again(self) -> None:
        # given: the first two reads are refused by the quota
        client = _QuotaClient(_requests("a", 1), refusals=2)
        waits: list[float] = []
        source = CloudLoggingFailureSource(client, _iam(), sleep=waits.append)

        # when
        read = source.read_failures(["a"], NOW - timedelta(hours=1), NOW, limit=10)

        # then
        assert [failure.project_id for failure in read.failures] == ["a"]
        assert read.unreachable == () and waits == [1, 2]

    def test_given_the_logging_quota_stays_exhausted_when_reading_then_reports_the_projects_unreachable(self) -> None:
        # given
        client = _QuotaClient(_requests("a", 1), refusals=100)
        source = CloudLoggingFailureSource(client, _iam(), retries=2, sleep=lambda _: None)

        # when
        read = source.read_failures(["a"], NOW - timedelta(hours=1), NOW, limit=10)

        # then
        assert [(item.project_id, item.reason.split(":")[0]) for item in read.unreachable] == [
            ("a", "Cloud Logging read quota exhausted")
        ]

    def test_given_noisy_project_when_reading_then_cuts_it_and_reads_the_others_again(self) -> None:
        # given: "noisy" alone fills the limit; "quiet" has one older entry
        client = _Client(_requests("noisy", 20) + _requests("quiet", 1, start=30))
        source = CloudLoggingFailureSource(client, _iam())

        # when
        read = source.read_failures(["noisy", "quiet"], NOW - timedelta(hours=1), NOW, limit=5)

        # then
        assert read.truncated_projects == ("noisy",)
        assert [failure.project_id for failure in read.failures].count("noisy") == 5
        assert "quiet" in {failure.project_id for failure in read.failures}
        assert client.calls == [["noisy", "quiet"], ["quiet"]]

    def test_given_project_without_logs_permission_when_reading_then_reports_it_and_skips_it(self) -> None:
        # given
        client = _Client(_requests("open", 1))
        source = CloudLoggingFailureSource(client, _iam(denied=frozenset({"closed"})))

        # when
        read = source.read_failures(["closed", "open"], NOW - timedelta(hours=1), NOW, limit=10)

        # then
        assert [(item.project_id, "roles/logging.viewer" in item.reason) for item in read.unreachable] == [
            ("closed", True)
        ]
        assert client.calls == [["open"]]

    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            # --- Case 1: missing role on a project of the batch ---
            (PermissionDenied("denied"), "roles/logging.viewer"),
            # --- Case 2: unknown project ---
            (NotFound("missing"), "not found"),
            # --- Case 3: any other API failure ---
            (InternalServerError("boom"), "failed"),
        ],
    )
    def test_given_api_error_on_a_batch_when_reading_then_reports_its_projects_unreachable(
        self, error: Exception, expected: str
    ) -> None:
        # given
        source = CloudLoggingFailureSource(_Client(error=error), _iam())

        # when
        read = source.read_failures(["a", "b"], NOW - timedelta(hours=1), NOW, limit=10)

        # then
        assert [item.project_id for item in read.unreachable] == ["a", "b"]
        assert all(expected in item.reason for item in read.unreachable)

    def test_given_projects_when_checking_access_then_returns_only_the_unreadable_ones(self) -> None:
        # when
        unreadable = CloudLoggingFailureSource(_Client(), _iam(denied=frozenset({"b"}))).unreadable(["a", "b"])

        # then
        assert list(unreadable) == ["b"]
